"""按 site_id 注册插件。核心包不 import 具体站点。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.protocols import SitePlugin


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, SitePlugin] = {}

    def register(self, plugin: SitePlugin) -> None:
        self._plugins[plugin.site_id] = plugin

    def get(self, site_id: str) -> SitePlugin:
        try:
            return self._plugins[site_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown site plugin: {site_id}") from exc

    def match_url(self, url: str) -> SitePlugin | None:
        for plugin in self._plugins.values():
            if plugin.matches(url):
                return plugin
        return None
