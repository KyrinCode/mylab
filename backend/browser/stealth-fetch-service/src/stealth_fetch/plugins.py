"""站点插件。路由键是 session.site_id；allowed_domains 只校验 URL 属于该站点。"""

from __future__ import annotations

import asyncio
from typing import Protocol
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from stealth_fetch.credentials import CredentialStore
from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError, PluginError
from stealth_fetch.models import (
    Credentials,
    HumanInputKind,
    HumanInputRequest,
    Job,
    JobState,
    LoginOutcome,
    LoginState,
    PageHandle,
    Session,
    transition_job,
)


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
    page: PageHandle

    async def credentials(self) -> Credentials: ...

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        *,
        timeout_s: float | None = None,
        screenshot_png: bytes | None = None,
    ) -> str: ...


class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]
    min_interval_s: float
    public_paths: tuple[str, ...]

    def passive_logged_in(self, *, final_url: str, html: str) -> LoginState: ...

    async def login(self, ctx: PluginContext) -> LoginOutcome: ...


class RuntimePluginContext:
    def __init__(
        self,
        *,
        session: Session,
        driver: BrowserDriver,
        page: PageHandle,
        credentials: CredentialStore,
        job: Job,
        human_input_timeout_s: float,
    ) -> None:
        self.session = session
        self.driver = driver
        self.page = page
        self._credentials = credentials
        self._job = job
        self._default_timeout = human_input_timeout_s

    async def credentials(self) -> Credentials:
        if not self.session.credential_ref:
            raise FetchError(ErrorCode.LOGIN_REQUIRED, "session has no credential_ref")
        try:
            return await self._credentials.get(self.session.credential_ref)
        except FetchError:
            raise
        except Exception as exc:
            raise FetchError(ErrorCode.LOGIN_REQUIRED, f"missing credentials: {exc}") from exc

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        *,
        timeout_s: float | None = None,
        screenshot_png: bytes | None = None,
    ) -> str:
        timeout = self._default_timeout if timeout_s is None else timeout_s
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[str] = loop.create_future()
        request_id = str(uuid4())
        self._job.waiter = waiter
        self._job.human_input = HumanInputRequest(
            input_request_id=request_id,
            kind=kind,
            prompt=prompt,
            timeout_s=timeout,
            screenshot_png=screenshot_png,
        )
        transition_job(self._job, JobState.NEEDS_INPUT)
        if self._job.settled is not None:
            self._job.settled.set()
        try:
            return await asyncio.wait_for(waiter, timeout=timeout)
        except TimeoutError as exc:
            raise FetchError(ErrorCode.HUMAN_INPUT_TIMEOUT, "human input timed out") from exc
        finally:
            self._job.human_input = None
            self._job.waiter = None
            if self._job.state is JobState.NEEDS_INPUT:
                transition_job(self._job, JobState.RUNNING)


def load_plugins(directory: str, extra_dirs: list[str] | tuple[str, ...] | None = None) -> PluginRegistry:
    registry = PluginRegistry()
    directories = [directory, str(Path(directory) / "private"), *(extra_dirs or ())]
    seen: set[str] = set()
    for item in directories:
        root = Path(item)
        key = str(root.resolve()) if root.exists() else str(root)
        if key in seen:
            continue
        seen.add(key)
        _load_plugin_dir(registry, root)
    return registry


def _load_plugin_dir(registry: PluginRegistry, root: Path) -> None:
    import importlib.util

    if not root.is_dir():
        return
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"stealth_sites_{path.stem}_{abs(hash(str(path)))}", path)
        if spec is None or spec.loader is None:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"cannot load plugin: {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for value in vars(module).values():
            if not isinstance(value, type):
                continue
            if not hasattr(value, "site_id") or not hasattr(value, "passive_logged_in"):
                continue
            registry.register(value())


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, SitePlugin] = {}

    def register(self, plugin: SitePlugin) -> None:
        if plugin.site_id in self._plugins:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"duplicate site_id: {plugin.site_id}")
        if not plugin.allowed_domains:
            raise FetchError(ErrorCode.INVALID_REQUEST, "plugin needs allowed_domains")
        self._plugins[plugin.site_id] = plugin

    def get(self, site_id: str) -> SitePlugin:
        try:
            return self._plugins[site_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown site: {site_id}") from exc

    def bind(self, url: str, site_id: str) -> SitePlugin:
        plugin = self.get(site_id)
        host = hostname_of(url)
        if not any(host_matches(host, pattern) for pattern in plugin.allowed_domains):
            raise FetchError(ErrorCode.INVALID_REQUEST, f"url does not belong to site {site_id}")
        return plugin


def resolve_login_state(plugin: SitePlugin, url: str, html: str) -> LoginState:
    try:
        state = plugin.passive_logged_in(final_url=url, html=html)
    except NotImplementedError as exc:
        raise PluginError("passive_logged_in is not implemented") from exc
    except Exception as exc:
        raise PluginError(str(exc)) from exc
    if state is LoginState.UNKNOWN and _is_public(plugin, url):
        return LoginState.LOGGED_IN
    if state is LoginState.UNKNOWN:
        return LoginState.LOGGED_OUT
    return state


def _is_public(plugin: SitePlugin, url: str) -> bool:
    path = urlparse(url).path or "/"
    return any(path.startswith(prefix) for prefix in getattr(plugin, "public_paths", ()))
