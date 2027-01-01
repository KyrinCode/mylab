"""会话存储。第一期内存实现；落盘格式评审后再定。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Session


class MemorySessionStore:
    def __init__(self) -> None:
        self._items: dict[str, Session] = {}

    async def get(self, session_id: str) -> Session:
        try:
            return self._items[session_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.SESSION_NOT_FOUND, f"unknown session: {session_id}") from exc

    async def save(self, session: Session) -> None:
        self._items[session.session_id] = session

    async def put(self, session: Session) -> None:
        await self.save(session)
