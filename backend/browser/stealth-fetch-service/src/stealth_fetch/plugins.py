"""站点插件：按域名路由，负责登录和被动登录标记。"""

from __future__ import annotations

import asyncio
from typing import Protocol
from urllib.parse import urlparse

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import (
    BrowserHandle,
    Credentials,
    FetchRequest,
    HumanInputKind,
    HumanInputRequest,
    Job,
    JobState,
    LoginOutcome,
    Session,
)
from stealth_fetch.credentials import CredentialStore


def hostname_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().rstrip(".")


def host_matches(host: str, pattern: str) -> bool:
    pattern = pattern.lower().rstrip(".")
    if pattern.startswith("*."):
        suffix = pattern[1:]
        return host.endswith(suffix) and host != suffix[1:]
    return host == pattern or host.endswith("." + pattern)


class PluginContext(Protocol):
    session: Session
    driver: BrowserDriver
    handle: BrowserHandle

    async def credentials(self) -> Credentials: ...

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        timeout_s: float,
        *,
        screenshot_png: bytes | None = None,
    ) -> str: ...


class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]
    min_interval_s: float

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None: ...

    async def login(self, ctx: PluginContext) -> LoginOutcome: ...

    async def active_logged_in(self, driver: BrowserDriver, handle: BrowserHandle) -> bool | None:
        """可选钩子。服务不调度；插件若需要可在 login 里自己调用。"""


class RuntimePluginContext:
    def __init__(
        self,
        *,
        session: Session,
        driver: BrowserDriver,
        handle: BrowserHandle,
        credentials: CredentialStore,
        job: Job,
    ) -> None:
        self.session = session
        self.driver = driver
        self.handle = handle
        self._credentials = credentials
        self._job = job

    async def credentials(self) -> Credentials:
        if not self.session.credential_ref:
            raise FetchError(ErrorCode.INTERNAL, "session has no credential_ref")
        return await self._credentials.get(self.session.credential_ref)

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        timeout_s: float,
        *,
        screenshot_png: bytes | None = None,
    ) -> str:
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[str] = loop.create_future()
        self._job.waiter = waiter
        self._job.human_input = HumanInputRequest(
            kind=kind,
            prompt=prompt,
            timeout_s=timeout_s,
            screenshot_png=screenshot_png,
        )
        self._job.state = JobState.NEEDS_INPUT
        try:
            return await asyncio.wait_for(waiter, timeout=timeout_s)
        except TimeoutError as exc:
            raise FetchError(ErrorCode.HUMAN_INPUT_TIMEOUT, "human input timed out") from exc
        finally:
            self._job.human_input = None
            self._job.waiter = None
            if self._job.state is JobState.NEEDS_INPUT:
                self._job.state = JobState.RUNNING


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, SitePlugin] = {}

    def register(self, plugin: SitePlugin) -> None:
        if not plugin.allowed_domains:
            raise FetchError(ErrorCode.INVALID_REQUEST, "plugin needs allowed_domains")
        self._plugins[plugin.site_id] = plugin

    def get(self, site_id: str) -> SitePlugin:
        try:
            return self._plugins[site_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown plugin: {site_id}") from exc

    def route(self, url: str, site_id: str) -> SitePlugin:
        plugin = self.get(site_id)
        host = hostname_of(url)
        if not any(host_matches(host, pattern) for pattern in plugin.allowed_domains):
            raise FetchError(ErrorCode.INVALID_REQUEST, f"no plugin route for host {host}")
        return plugin
