"""服务内部边界。Orchestrator 只依赖这些 Protocol。"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from stealth_fetch.models import (
    BBox,
    BrowserHandle,
    ChallengeDetection,
    ChallengeOutcome,
    ClickProfile,
    Cookie,
    Credentials,
    FetchRequest,
    FetchResult,
    FrameInfo,
    HumanAttachment,
    HumanInputKind,
    HumanInputRequest,
    HumanInputResponse,
    HumanNotice,
    LaunchSpec,
    Job,
    LoginOutcome,
    NavigationInfo,
    Point,
    Session,
)


class Clock(Protocol):
    async def sleep(self, seconds: float) -> None: ...

    def now(self) -> datetime: ...


class BrowserDriver(Protocol):
    name: str

    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...

    async def close(self, handle: BrowserHandle) -> None: ...

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo: ...

    async def content(self, handle: BrowserHandle) -> str: ...

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes: ...

    async def cookies(self, handle: BrowserHandle) -> list[Cookie]: ...

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]: ...

    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None: ...

    async def current_url(self, handle: BrowserHandle) -> str: ...

    async def is_alive(self, handle: BrowserHandle) -> bool: ...


class ChallengeContext(Protocol):
    remaining_timeout_s: float
    trace_id: str

    async def ask_human_takeover(self, prompt: str, timeout_s: float) -> bool: ...


class ChallengeHandler(Protocol):
    vendor: str

    async def detect(
        self, driver: BrowserDriver, handle: BrowserHandle
    ) -> ChallengeDetection | None: ...

    async def resolve(
        self,
        driver: BrowserDriver,
        handle: BrowserHandle,
        detection: ChallengeDetection,
        ctx: ChallengeContext,
    ) -> ChallengeOutcome: ...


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
        attachment: HumanAttachment | None = None,
        choices: tuple[str, ...] | None = None,
    ) -> HumanInputResponse: ...

    async def totp_code(self) -> str | None: ...

    async def email_code(self, *, since: datetime, pattern: str) -> str | None: ...


class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]
    credential_prefixes: tuple[str, ...]

    def matches(self, url: str) -> bool: ...

    def allows_navigation(self, url: str) -> bool: ...

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None:
        """零额外流量：根据最终 URL、登录跳转和页面标记判断。None 表示无法判断。"""

    async def is_logged_in(self, driver: BrowserDriver, handle: BrowserHandle) -> bool:
        """主动检查：访问账户页。只在空闲超过 N 分钟或敏感操作前调用。"""

    async def login(self, ctx: PluginContext) -> LoginOutcome: ...

    async def before_fetch(self, ctx: PluginContext, request: FetchRequest) -> None: ...

    async def after_fetch(self, ctx: PluginContext, result: FetchResult) -> FetchResult: ...


class HumanInputBroker(Protocol):
    async def request(self, req: HumanInputRequest) -> HumanInputResponse: ...

    async def notify(self, notice: HumanNotice) -> None: ...


class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...


class SessionStore(Protocol):
    async def get(self, session_id: str) -> Session: ...

    async def save(self, session: Session) -> None: ...


class JobQueue(Protocol):
    async def enqueue(self, job: Job) -> str: ...

    async def dequeue(self) -> Job: ...

    async def complete(self, job_id: str, result: FetchResult) -> None: ...


# 旧名保留。
TaskQueue = JobQueue


class RateLimiter(Protocol):
    async def acquire(self, site_id: str) -> None: ...
