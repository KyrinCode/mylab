"""插件运行时上下文：凭据与人工输入都经由此处，插件自己不做这些 I/O。"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import (
    BrowserHandle,
    Credentials,
    HumanAttachment,
    HumanInputKind,
    HumanInputRequest,
    HumanInputResponse,
    Session,
)
from stealth_fetch.protocols import BrowserDriver, CredentialStore, HumanInputBroker


class RuntimePluginContext:
    def __init__(
        self,
        *,
        session: Session,
        driver: BrowserDriver,
        handle: BrowserHandle,
        broker: HumanInputBroker,
        credentials: CredentialStore,
        human_timeout_s: float = 180.0,
    ) -> None:
        self.session = session
        self.driver = driver
        self.handle = handle
        self._broker = broker
        self._credentials = credentials
        self._human_timeout_s = human_timeout_s

    async def credentials(self) -> Credentials:
        if not self.session.credential_ref:
            raise FetchError(ErrorCode.CREDENTIAL_UNAVAILABLE, "session has no credential_ref")
        return await self._credentials.get(self.session.credential_ref)

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        timeout_s: float,
        *,
        attachment: HumanAttachment | None = None,
        choices: tuple[str, ...] | None = None,
    ) -> HumanInputResponse:
        req = HumanInputRequest(
            request_id=str(uuid4()),
            session_id=self.session.session_id,
            kind=kind,
            prompt=prompt,
            timeout_s=timeout_s or self._human_timeout_s,
            attachment=attachment,
            choices=choices,
        )
        return await self._broker.request(req)

    async def totp_code(self) -> str | None:
        # TODO: 若 session.totp_ref 存在，从 vault 取 secret，再用 pyotp 生成。
        return None

    async def email_code(self, *, since: datetime, pattern: str) -> str | None:
        # TODO: 若 session.imap_ref 存在，用 IMAP 取信并按 pattern 抽取。
        _ = (since, pattern)
        return None
