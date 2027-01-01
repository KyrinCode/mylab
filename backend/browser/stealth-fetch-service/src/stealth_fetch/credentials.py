"""凭据存储。本地用环境变量或 JSON 文件，按 credential_ref 取值。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import Credentials


class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...


class LocalCredentialStore:
    """先查环境变量 STEALTH_CRED_<REF>，再查 JSON 文件。"""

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
            data = json.loads(raw)
            return Credentials(
                username=str(data["username"]),
                password=str(data["password"]),
                extra=dict(data.get("extra") or {}),
            )
        if self.path and self.path.is_file():
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            item = payload.get(credential_ref)
            if item:
                return Credentials(
                    username=str(item["username"]),
                    password=str(item["password"]),
                    extra=dict(item.get("extra") or {}),
                )
        raise FetchError(ErrorCode.INTERNAL, f"credential ref not found: {credential_ref}")
