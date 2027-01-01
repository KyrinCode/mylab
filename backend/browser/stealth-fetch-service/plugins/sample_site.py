"""示例站点插件。不访问真实网站。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode
from stealth_fetch.models import LoginOutcome
from stealth_fetch.plugins import PluginContext, host_matches, hostname_of


class SampleSitePlugin:
    site_id = "sample"
    allowed_domains = ("sample.test", "accounts.sample.test")
    min_interval_s = 0.0

    def matches_host(self, url: str) -> bool:
        host = hostname_of(url)
        return any(host_matches(host, pattern) for pattern in self.allowed_domains)

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None:
        if final_url.startswith("https://sample.test/login") or "accounts.sample.test" in final_url:
            return False
        if "data-login-form" in html:
            return False
        if "data-logged-in" in html:
            return True
        return False

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        creds = await ctx.credentials()
        _ = creds.username
        code = await ctx.ask_human("text", "请输入示例站点 OTP", timeout_s=30.0)
        if not code:
            return LoginOutcome(ok=False, error_code=ErrorCode.LOGIN_REQUIRED)
        return LoginOutcome(ok=True)

    async def active_logged_in(self, driver: object, handle: object) -> bool | None:
        return None
