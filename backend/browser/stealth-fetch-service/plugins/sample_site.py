"""示例站点插件。不访问真实网站，只演示登录、被动检查与 ask_human 边界。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode
from stealth_fetch.models import FetchRequest, FetchResult, LoginOutcome
from stealth_fetch.plugin.scope import url_allowed
from stealth_fetch.protocols import BrowserDriver, PluginContext


class SampleSitePlugin:
    site_id = "sample"
    allowed_domains = ("sample.test", "accounts.sample.test")
    credential_prefixes = ("vault/sample",)
    login_url_prefix = "https://sample.test/login"
    logged_in_marker = "data-logged-in"
    logged_out_markers = ("data-login-form",)

    def matches(self, url: str) -> bool:
        return url_allowed(url, self.allowed_domains, allow_service_hosts=False)

    def allows_navigation(self, url: str) -> bool:
        return url_allowed(url, self.allowed_domains, allow_service_hosts=True)

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None:
        if final_url.startswith(self.login_url_prefix) or "accounts.sample.test" in final_url:
            return False
        if any(marker in html for marker in self.logged_out_markers):
            return False
        if self.logged_in_marker in html:
            return True
        return False

    async def is_logged_in(self, driver: BrowserDriver, handle: object) -> bool:
        html = await driver.content(handle)  # type: ignore[arg-type]
        url = await driver.current_url(handle)  # type: ignore[arg-type]
        return self.passive_logged_in(final_url=url, html=html) is True

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        creds = await ctx.credentials()
        # 骨架不操作真实表单。真实插件会在这里填用户名密码。
        _ = creds.username
        totp = await ctx.totp_code()
        if totp is None:
            reply = await ctx.ask_human("otp", "请输入示例站点 OTP", timeout_s=30.0)
            if reply.timed_out:
                return LoginOutcome(ok=False, error_code=ErrorCode.HUMAN_INPUT_TIMEOUT)
            if reply.rejected or not reply.value:
                return LoginOutcome(ok=False, error_code=ErrorCode.HUMAN_INPUT_REJECTED)
        return LoginOutcome(ok=True)

    async def before_fetch(self, ctx: PluginContext, request: FetchRequest) -> None:
        _ = (ctx, request)

    async def after_fetch(self, ctx: PluginContext, result: FetchResult) -> FetchResult:
        _ = ctx
        return result
