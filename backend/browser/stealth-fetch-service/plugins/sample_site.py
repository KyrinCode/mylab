"""示例站点插件。不访问真实网站，只演示登录与 ask_human 边界。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode
from stealth_fetch.models import FetchRequest, FetchResult, LoginOutcome
from stealth_fetch.protocols import BrowserDriver, PluginContext


class SampleSitePlugin:
    site_id = "sample"
    origins = ("https://sample.test",)

    def matches(self, url: str) -> bool:
        return url.startswith(self.origins)

    async def is_logged_in(self, driver: BrowserDriver, handle: object) -> bool:
        html = await driver.content(handle)  # type: ignore[arg-type]
        return "data-logged-in" in html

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
