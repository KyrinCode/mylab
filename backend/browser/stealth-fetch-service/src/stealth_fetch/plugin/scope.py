"""按域名做插件作用域：路由、导航白名单、凭据前缀。"""

from __future__ import annotations

from urllib.parse import urlparse

from stealth_fetch.errors import ErrorCode, FetchError

# 挑战基础设施由服务放行，不要求每个插件自己声明。
SERVICE_NAVIGATION_HOSTS = (
    "challenges.cloudflare.com",
)


def hostname_of(url: str) -> str:
    host = urlparse(url).hostname or ""
    return host.lower().rstrip(".")


def host_matches(host: str, pattern: str) -> bool:
    host = host.lower().rstrip(".")
    pattern = pattern.lower().rstrip(".")
    if pattern.startswith("*."):
        suffix = pattern[1:]  # .example.com
        return host.endswith(suffix) and host != suffix[1:]
    return host == pattern or host.endswith("." + pattern)


def url_allowed(url: str, allowed_domains: tuple[str, ...], *, allow_service_hosts: bool = True) -> bool:
    host = hostname_of(url)
    if not host:
        return False
    if allow_service_hosts and any(host_matches(host, item) for item in SERVICE_NAVIGATION_HOSTS):
        return True
    return any(host_matches(host, pattern) for pattern in allowed_domains)


def assert_request_domain(url: str, allowed_domains: tuple[str, ...]) -> None:
    if not url_allowed(url, allowed_domains, allow_service_hosts=False):
        raise FetchError(
            ErrorCode.DOMAIN_NOT_ALLOWED,
            f"url host is outside plugin allowed_domains: {hostname_of(url)}",
        )


def assert_navigation_domain(url: str, allowed_domains: tuple[str, ...]) -> None:
    if not url_allowed(url, allowed_domains, allow_service_hosts=True):
        raise FetchError(
            ErrorCode.DOMAIN_ESCAPE,
            f"navigation left plugin allowed_domains: {hostname_of(url)}",
        )


def credential_ref_allowed(credential_ref: str, prefixes: tuple[str, ...]) -> bool:
    return any(credential_ref == prefix or credential_ref.startswith(prefix.rstrip("/") + "/") for prefix in prefixes)
