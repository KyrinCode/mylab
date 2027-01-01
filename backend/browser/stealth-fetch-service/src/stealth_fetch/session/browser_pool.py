"""按会话常驻 persistent context。服务存活期间不因空闲关闭；崩溃或卡住则重启。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from stealth_fetch.models import BrowserHandle, LaunchSpec, Session
from stealth_fetch.protocols import BrowserDriver


class BrowserHealth(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    RELAUNCHING = "relaunching"


@dataclass
class WarmBrowser:
    handle: BrowserHandle
    launch_spec: LaunchSpec
    fetch_count: int = 0
    last_used_at: datetime | None = None
    health: BrowserHealth = BrowserHealth.HEALTHY


class BrowserPool:
    def __init__(
        self,
        driver: BrowserDriver,
        *,
        recycle_after_fetches: int | None = None,
    ) -> None:
        self.driver = driver
        self.recycle_after_fetches = recycle_after_fetches
        self._warm: dict[str, WarmBrowser] = {}

    def health_of(self, session_id: str) -> BrowserHealth | None:
        warm = self._warm.get(session_id)
        return None if warm is None else warm.health

    async def acquire(self, session: Session, spec: LaunchSpec) -> BrowserHandle:
        now = datetime.now(timezone.utc)
        warm = self._warm.get(session.session_id)
        if warm is not None:
            alive = await self.driver.is_alive(warm.handle)
            hung = warm.health is BrowserHealth.UNHEALTHY
            stale = (
                self.recycle_after_fetches is not None
                and warm.fetch_count >= self.recycle_after_fetches
            )
            if (not alive) or hung or stale:
                warm.health = BrowserHealth.RELAUNCHING
                await self._close(session.session_id)
                warm = None
        if warm is None:
            handle = await self.driver.launch(spec)
            warm = WarmBrowser(
                handle=handle,
                launch_spec=spec,
                last_used_at=now,
                health=BrowserHealth.HEALTHY,
            )
            self._warm[session.session_id] = warm
        return warm.handle

    async def release(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is None:
            return
        warm.fetch_count += 1
        warm.last_used_at = datetime.now(timezone.utc)
        if not await self.driver.is_alive(warm.handle):
            warm.health = BrowserHealth.UNHEALTHY
            return
        warm.health = BrowserHealth.HEALTHY
        if (
            self.recycle_after_fetches is not None
            and warm.fetch_count >= self.recycle_after_fetches
        ):
            await self._close(session_id)

    async def mark_unhealthy(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is not None:
            warm.health = BrowserHealth.UNHEALTHY

    async def close_all(self) -> None:
        for session_id in list(self._warm):
            await self._close(session_id)

    async def _close(self, session_id: str) -> None:
        warm = self._warm.pop(session_id, None)
        if warm is not None:
            await self.driver.close(warm.handle)
