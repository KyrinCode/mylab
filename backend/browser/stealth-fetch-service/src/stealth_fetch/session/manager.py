"""会话锁与状态推进。同一 session 同时只允许一个浏览器任务。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Session, SessionState
from stealth_fetch.session.store import MemorySessionStore


class SessionManager:
    def __init__(self, store: MemorySessionStore) -> None:
        self.store = store
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id] = lock
        return lock

    @asynccontextmanager
    async def hold(self, session_id: str) -> AsyncIterator[Session]:
        session = await self.store.get(session_id)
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
