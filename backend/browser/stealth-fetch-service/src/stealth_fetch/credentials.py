"""凭据存储。本地文件必须是 0600。"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Protocol

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Credentials


class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...


class LocalCredentialStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self._memory: dict[str, Credentials] = {}

    def put(self, credential_ref: str, credentials: Credentials) -> None:
        self._memory[credential_ref] = credentials

    async def get(self, credential_ref: str) -> Credentials:
        if credential_ref in self._memory:
            return self._memory[credential_ref]
        env_key = "STEALTH_CRED_" + credential_ref.replace("/", "_").replace("-", "_").upper()
        raw = os.environ.get(env_key)
        if raw:
            return _from_mapping(json.loads(raw))
        if self.path and self.path.is_file():
            _require_private(self.path)
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            item = payload.get(credential_ref)
            if item:
                return _from_mapping(item)
        raise FetchError(ErrorCode.LOGIN_REQUIRED, f"missing credentials: {credential_ref}")


def _from_mapping(data: dict) -> Credentials:
    return Credentials(
        username=str(data["username"]),
        password=str(data["password"]),
        extra=dict(data.get("extra") or {}),
    )


def _require_private(path: Path) -> None:
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise FetchError(ErrorCode.INVALID_REQUEST, f"credentials file must be 0600: {path}")
