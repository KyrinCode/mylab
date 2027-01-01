"""按会话保温 persistent context。空闲超时关闭，达到次数后回收，崩溃则重启。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from stealth_fetch.models import BrowserHandle, LaunchSpec, Session
from stealth_fetch.protocols import BrowserDriver


@dataclass
class WarmBrowser:
    handle: BrowserHandle
    launch_spec: LaunchSpec
    fetch_count: int = 0
    last_used_at: datetime | None = None


class BrowserPool:
    def __init__(
        self,
        driver: BrowserDriver,
        *,
        idle_timeout_s: float = 600.0,
        recycle_after_fetches: int = 300,
    ) -> None:
        self.driver = driver
        self.idle_timeout_s = idle_timeout_s
        self.recycle_after_fetches = recycle_after_fetches
        self._warm: dict[str, WarmBrowser] = {}

    async def acquire(self, session: Session, spec: LaunchSpec) -> BrowserHandle:
        now = datetime.now(timezone.utc)
        warm = self._warm.get(session.session_id)
        if warm is not None:
            idle = warm.last_used_at and now - warm.last_used_at > timedelta(seconds=self.idle_timeout_s)
            stale = warm.fetch_count >= self.recycle_after_fetches
            alive = await self.driver.is_alive(warm.handle)
            if idle or stale or not alive:
                await self._close(session.session_id)
                warm = None
        if warm is None:
            handle = await self.driver.launch(spec)
            warm = WarmBrowser(handle=handle, launch_spec=spec, last_used_at=now)
            self._warm[session.session_id] = warm
        return warm.handle

    async def release(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is None:
            return
        warm.fetch_count += 1
        warm.last_used_at = datetime.now(timezone.utc)
        if warm.fetch_count >= self.recycle_after_fetches:
            await self._close(session_id)

    async def close_idle(self, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        expired = [
            session_id
            for session_id, warm in self._warm.items()
            if warm.last_used_at and now - warm.last_used_at > timedelta(seconds=self.idle_timeout_s)
        ]
        for session_id in expired:
            await self._close(session_id)

    async def close_all(self) -> None:
        for session_id in list(self._warm):
            await self._close(session_id)

    async def _close(self, session_id: str) -> None:
        warm = self._warm.pop(session_id, None)
        if warm is not None:
            await self.driver.close(warm.handle)
