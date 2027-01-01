"""会话：一份 profile、常驻浏览器、冷却时间戳。串行由编排器的全局锁保证。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BrowserHandle, LaunchSpec, Session, SessionState


class BrowserHealth(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    RELAUNCHING = "relaunching"


@dataclass
class WarmBrowser:
    handle: BrowserHandle
    fetch_count: int = 0
    health: BrowserHealth = BrowserHealth.HEALTHY


class SessionManager:
    def __init__(
        self,
        driver: BrowserDriver,
        *,
        recycle_after_fetches: int | None = None,
        cooldown_s: float = 1800.0,
        proxy: str | None = None,
    ) -> None:
        self.driver = driver
        self.recycle_after_fetches = recycle_after_fetches
        self.cooldown_s = cooldown_s
        self.proxy = proxy
        self._sessions: dict[str, Session] = {}
        self._warm: dict[str, WarmBrowser] = {}

    def add(self, session: Session) -> None:
        for other in self._sessions.values():
            if other.session_id != session.session_id and other.user_data_dir == session.user_data_dir:
                raise FetchError(ErrorCode.INVALID_REQUEST, "profile dir must be unique per session")
        self._sessions[session.session_id] = session

    def get(self, session_id: str, *, check_cooldown: bool = True) -> Session:
        try:
            session = self._sessions[session_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown session: {session_id}") from exc
        now = datetime.now(timezone.utc)
        if session.cooldown_until and session.cooldown_until > now:
            session.state = SessionState.COOLDOWN
            if check_cooldown:
                raise FetchError(ErrorCode.SESSION_COOLDOWN, f"session {session_id} is cooling down")
            return session
        if session.state is SessionState.COOLDOWN:
            session.state = SessionState.READY
            session.cooldown_until = None
        return session

    def mark_needs_login(self, session: Session) -> None:
        session.state = SessionState.NEEDS_LOGIN

    def mark_ready(self, session: Session) -> None:
        session.state = SessionState.READY

    def enter_cooldown(self, session: Session) -> None:
        session.state = SessionState.COOLDOWN
        session.cooldown_until = datetime.now(timezone.utc) + timedelta(seconds=self.cooldown_s)

    async def acquire_browser(self, session: Session) -> BrowserHandle:
        warm = self._warm.get(session.session_id)
        if warm is not None:
            alive = await self.driver.is_alive(warm.handle)
            stale = (
                self.recycle_after_fetches is not None
                and warm.fetch_count >= self.recycle_after_fetches
            )
            if (not alive) or warm.health is BrowserHealth.UNHEALTHY or stale:
                warm.health = BrowserHealth.RELAUNCHING
                await self.driver.close(warm.handle)
                self._warm.pop(session.session_id, None)
                warm = None
        if warm is None:
            handle = await self.driver.launch(
                LaunchSpec(user_data_dir=session.user_data_dir, proxy=self.proxy)
            )
            warm = WarmBrowser(handle=handle)
            self._warm[session.session_id] = warm
        return warm.handle

    async def release_browser(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is None:
            return
        warm.fetch_count += 1
        if not await self.driver.is_alive(warm.handle):
            warm.health = BrowserHealth.UNHEALTHY
            return
        warm.health = BrowserHealth.HEALTHY
        if (
            self.recycle_after_fetches is not None
            and warm.fetch_count >= self.recycle_after_fetches
        ):
            await self.driver.close(warm.handle)
            self._warm.pop(session_id, None)

    async def mark_browser_unhealthy(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is not None:
            warm.health = BrowserHealth.UNHEALTHY

    def health_of(self, session_id: str) -> BrowserHealth | None:
        warm = self._warm.get(session_id)
        return None if warm is None else warm.health

    async def close_all(self) -> None:
        for session_id, warm in list(self._warm.items()):
            await self.driver.close(warm.handle)
            self._warm.pop(session_id, None)
