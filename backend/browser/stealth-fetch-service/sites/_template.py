"""新站点插件模板。放在 sites/ 目录。

复制本文件为 sites/<site_id>.py，改 site_id / allowed_domains / 登录与被动检查。
插件是所有者自己的代码：只通过 ctx 取凭据、要人工输入、操作当前浏览器。
框架侧的路由与上下文仍在 stealth_fetch.plugins。
"""

from __future__ import annotations

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.models import BrowserHandle, LoginOutcome
from stealth_fetch.plugins import PluginContext


class TemplatePlugin:
    site_id = "example"
    allowed_domains = ("example.com", "accounts.example.com")  # 含 SSO 跳转域，仅用于路由
    min_interval_s = 2.0

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None:
        """每次 fetch 结果上做零额外流量检查。True/False/None=无法判断。"""
        if "/login" in final_url:
            return False
        if "data-logged-in" in html:
            return True
        return None

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        creds = await ctx.credentials()
        _ = creds.username
        # 如需 OTP：code = await ctx.ask_human("text", "请输入验证码", timeout_s=120)
        return LoginOutcome(ok=True)

    async def active_logged_in(self, driver: BrowserDriver, handle: BrowserHandle) -> bool | None:
        """可选。服务不会调度；需要时由插件在 login 或其他流程里自己调用。"""
        return None
