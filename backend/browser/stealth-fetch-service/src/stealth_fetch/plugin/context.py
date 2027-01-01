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
from stealth_fetch.plugin.scope import credential_ref_allowed
from stealth_fetch.protocols import BrowserDriver, CredentialStore, HumanInputBroker, SitePlugin


class RuntimePluginContext:
    def __init__(
        self,
        *,
        session: Session,
        plugin: SitePlugin,
        driver: BrowserDriver,
        handle: BrowserHandle,
        broker: HumanInputBroker,
        credentials: CredentialStore,
        human_timeout_s: float = 180.0,
    ) -> None:
        if session.site_id != plugin.site_id:
            raise FetchError(ErrorCode.INVALID_REQUEST, "session is not bound to this plugin")
        self.session = session
        self.plugin = plugin
        self.driver = driver
        self.handle = handle
        self._broker = broker
        self._credentials = credentials
        self._human_timeout_s = human_timeout_s

    async def credentials(self) -> Credentials:
        ref = self.session.credential_ref
        if not ref:
            raise FetchError(ErrorCode.CREDENTIAL_UNAVAILABLE, "session has no credential_ref")
        if not credential_ref_allowed(ref, self.plugin.credential_prefixes):
            raise FetchError(
                ErrorCode.CREDENTIAL_UNAVAILABLE,
                "plugin cannot read credential refs outside its own prefixes",
            )
        return await self._credentials.get(ref)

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
        ref = self.session.totp_ref
        if ref and not credential_ref_allowed(ref, self.plugin.credential_prefixes):
            raise FetchError(ErrorCode.CREDENTIAL_UNAVAILABLE, "totp_ref is outside plugin scope")
        # TODO: 若 session.totp_ref 存在，从 vault 取 secret，再用 pyotp 生成。
        return None

    async def email_code(self, *, since: datetime, pattern: str) -> str | None:
        ref = self.session.imap_ref
        if ref and not credential_ref_allowed(ref, self.plugin.credential_prefixes):
            raise FetchError(ErrorCode.CREDENTIAL_UNAVAILABLE, "imap_ref is outside plugin scope")
        # TODO: 若 session.imap_ref 存在，用 IMAP 取信并按 pattern 抽取。
        _ = (since, pattern)
        return None
