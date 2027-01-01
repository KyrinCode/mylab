"""会话锁与状态推进。同一 session 同时只允许一个浏览器任务。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Session, SessionState
from stealth_fetch.session.store import MemorySessionStore


class SessionManager:
    def __init__(self, store: MemorySessionStore, *, cooldown_s: float = 1800.0) -> None:
        self.store = store
        self.cooldown_s = cooldown_s
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id] = lock
        return lock

    def needs_active_check(
        self,
        session: Session,
        *,
        idle_minutes: float,
        sensitive: bool,
        now: datetime | None = None,
    ) -> bool:
        if sensitive:
            return True
        now = now or datetime.now(timezone.utc)
        stamp = session.last_active_check_at or session.last_ok_at
        if stamp is None:
            return False
        return now - stamp > timedelta(minutes=idle_minutes)

    async def enter_cooldown(self, session: Session, *, reason: str) -> None:
        session.state = SessionState.COOLDOWN
        session.cooldown_until = datetime.now(timezone.utc) + timedelta(seconds=self.cooldown_s)
        await self.store.save(session)
        _ = reason

    @asynccontextmanager
    async def hold(self, session_id: str) -> AsyncIterator[Session]:
        session = await self.store.get(session_id)
        now = datetime.now(timezone.utc)
        if session.state == SessionState.COOLDOWN:
            if session.cooldown_until and session.cooldown_until > now:
                raise FetchError(ErrorCode.SESSION_COOLDOWN, f"session {session_id} is cooling down")
            session.state = SessionState.READY
            session.cooldown_until = None
            await self.store.save(session)
        if session.state in {SessionState.UNHEALTHY, SessionState.CLOSED}:
            raise FetchError(ErrorCode.SESSION_UNHEALTHY, f"session {session_id} is {session.state}")
        lock = self._lock_for(session_id)
        if lock.locked():
            raise FetchError(ErrorCode.SESSION_LOCKED, f"session {session_id} is locked")
        await lock.acquire()
        try:
            session.state = SessionState.BUSY
            await self.store.save(session)
            yield session
        finally:
            if session.state == SessionState.BUSY:
                session.state = SessionState.READY
                await self.store.save(session)
            lock.release()
