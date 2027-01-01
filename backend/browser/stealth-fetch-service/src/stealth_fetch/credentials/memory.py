"""内存凭据后端，仅用于测试。生产应换成 vault / secrets manager。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Credentials


class MemoryCredentialStore:
    def __init__(self, items: dict[str, Credentials] | None = None) -> None:
        self._items = dict(items or {})

    async def get(self, credential_ref: str) -> Credentials:
        try:
            return self._items[credential_ref]
        except KeyError as exc:
            raise FetchError(
                ErrorCode.CREDENTIAL_UNAVAILABLE,
                f"credential ref not found: {credential_ref}",
            ) from exc
