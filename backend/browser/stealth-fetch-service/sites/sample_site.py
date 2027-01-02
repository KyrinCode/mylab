"""示例站点插件。不访问真实网站。"""

from __future__ import annotations

from stealth_fetch.models import LoginOutcome, LoginState
from stealth_fetch.plugins import PluginContext


class SampleSitePlugin:
    site_id = "sample"
    allowed_domains = ("sample.test", "accounts.sample.test")
    min_interval_s = 0.0
    public_paths: tuple[str, ...] = ()
    login_url = "https://sample.test/login"

    def passive_logged_in(self, *, final_url: str, html: str) -> LoginState:
        if final_url.startswith("https://sample.test/login") or "accounts.sample.test" in final_url:
            return LoginState.LOGGED_OUT
        if "data-login-form" in html:
            return LoginState.LOGGED_OUT
        if "data-logged-in" in html:
            return LoginState.LOGGED_IN
        return LoginState.UNKNOWN

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        creds = await ctx.credentials()
        _ = creds.username
        code = await ctx.ask_human("text", "请输入示例站点 OTP")
        if not code:
            return LoginOutcome(ok=False, reason="empty otp")
        return LoginOutcome(ok=True)
