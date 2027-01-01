"""按域名把请求路由到插件。核心包不 import 具体站点。"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.plugin.scope import hostname_of, url_allowed
from stealth_fetch.protocols import SitePlugin


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, SitePlugin] = {}

    def register(self, plugin: SitePlugin) -> None:
        if not plugin.allowed_domains:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"plugin {plugin.site_id} has empty allowed_domains")
        self._plugins[plugin.site_id] = plugin

    def get(self, site_id: str) -> SitePlugin:
        try:
            return self._plugins[site_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown site plugin: {site_id}") from exc

    def match_url(self, url: str) -> SitePlugin | None:
        matched = [
            plugin
            for plugin in self._plugins.values()
            if url_allowed(url, plugin.allowed_domains, allow_service_hosts=False)
        ]
        if len(matched) > 1:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                f"ambiguous plugin route for host {hostname_of(url)}",
            )
        return matched[0] if matched else None

    def route(self, url: str, site_id: str | None = None) -> SitePlugin:
        if site_id:
            plugin = self.get(site_id)
            if not url_allowed(url, plugin.allowed_domains, allow_service_hosts=False):
                raise FetchError(
                    ErrorCode.DOMAIN_NOT_ALLOWED,
                    f"url is outside plugin {site_id} allowed_domains",
                )
            return plugin
        plugin = self.match_url(url)
        if plugin is None:
            raise FetchError(ErrorCode.DOMAIN_NOT_ALLOWED, f"no plugin for host {hostname_of(url)}")
        return plugin
