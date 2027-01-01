"""新站点插件模板。放在 sites/ 目录。

复制本文件为 sites/<site_id>.py。passive_logged_in 必须实现，不能返回含糊结果充数。
"""

from __future__ import annotations

from stealth_fetch.models import LoginOutcome, LoginState
from stealth_fetch.plugins import PluginContext


class TemplatePlugin:
    site_id = "example"
    allowed_domains = ("example.com", "accounts.example.com")
    min_interval_s = 2.0
    public_paths: tuple[str, ...] = ()
    login_url = "https://example.com/login"

    def passive_logged_in(self, *, final_url: str, html: str) -> LoginState:
        raise NotImplementedError

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        raise NotImplementedError
