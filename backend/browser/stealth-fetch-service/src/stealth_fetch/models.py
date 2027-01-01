"""对外与内部共用的数据模型。使用 dataclass，避免骨架强依赖 Pydantic。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from stealth_fetch.errors import ErrorCode, FetchError, error_layer, is_retryable

ReturnKind = Literal["html", "screenshot"]
WaitForKind = Literal["none", "load", "network_idle", "selector", "challenge_cleared"]
HumanInputKind = Literal["otp", "sms", "text", "choice", "image", "confirm"]
ChallengeFailKind = Literal["soft", "hard"]
LoginCheckKind = Literal["passive", "active"]

_ALLOWED_RETURNS = frozenset({"html", "screenshot"})
_ALLOWED_WAIT = frozenset({"none", "load", "network_idle", "selector", "challenge_cleared"})
_FORBIDDEN_REQUEST_KEYS = frozenset(
    {
        "password",
        "passwd",
        "otp",
        "cookie",
        "cookies",
        "user_agent",
        "proxy",
        "debug_return_cookies",
    }
)


class RunMode(str, Enum):
    LOCAL = "local"
    DOCKER = "docker"


class JobState(str, Enum):
    RUNNING = "running"
    NEEDS_INPUT = "needs_input"
    DONE = "done"
    FAILED = "failed"
    EXPIRED = "expired"


class SessionState(str, Enum):
    REGISTERED = "registered"
    LAUNCHING = "launching"
    READY = "ready"
    BUSY = "busy"
    CHALLENGING = "challenging"
    EXPIRED = "expired"
    LOGGING_IN = "logging_in"
    AWAITING_HUMAN = "awaiting_human"
    COOLDOWN = "cooldown"
    UNHEALTHY = "unhealthy"
    CLOSED = "closed"


@dataclass(frozen=True)
class Cookie:
    name: str
    value: str
    domain: str = ""
    path: str = "/"


@dataclass(frozen=True)
class BBox:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class FrameInfo:
    url: str
    bbox: BBox | None = None


@dataclass(frozen=True)
class ClickProfile:
    """已验证的 Turnstile 拟人点击参数。实现阶段应可配置。"""

    wait_before_s: float = 5.0
    min_box_px: float = 20.0
    offset_from_left_px: float = 30.0
    bezier_steps_min: int = 18
    bezier_steps_max: int = 28
    step_jitter_ms_min: int = 8
    step_jitter_ms_max: int = 25
    press_ms_min: int = 60
    press_ms_max: int = 120


@dataclass(frozen=True)
class ProxySpec:
    server: str
    username_ref: str | None = None
    password_ref: str | None = None


@dataclass(frozen=True)
class LaunchSpec:
    user_data_dir: str
    proxy: ProxySpec | None = None
    headed: bool = True
    channel: str = "chrome"
    executable_path: str | None = None
    no_viewport: bool = True
    run_mode: RunMode = RunMode.LOCAL


@dataclass
class BrowserHandle:
    """驱动私有句柄的薄包装。Orchestrator 不解读内部字段。"""

    session_id: str
    driver_name: str
    raw: Any = None


@dataclass(frozen=True)
class NavigationInfo:
    final_url: str
    status: int | None = None


@dataclass
class FetchRequest:
    url: str
    session_id: str
    wait_for: WaitForKind = "challenge_cleared"
    wait_selector: str | None = None
    returns: list[ReturnKind] = field(default_factory=lambda: ["html"])
    timeout_s: float = 60.0
    idempotency_key: str | None = None
    trace: bool = False
    sensitive: bool = False

    def validate(self) -> None:
        if not self.url or not self.session_id:
            raise FetchError(ErrorCode.INVALID_REQUEST, "url and session_id are required")
        if self.wait_for not in _ALLOWED_WAIT:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unsupported wait_for: {self.wait_for}")
        if self.wait_for == "selector" and not self.wait_selector:
            raise FetchError(ErrorCode.INVALID_REQUEST, "wait_selector is required")
        if not self.returns:
            raise FetchError(ErrorCode.INVALID_REQUEST, "returns must not be empty")
        unknown = [item for item in self.returns if item not in _ALLOWED_RETURNS]
        if unknown:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unsupported returns: {unknown}")
        if self.timeout_s <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "timeout_s must be positive")

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> FetchRequest:
        lowered = {str(key).lower() for key in data}
        banned = sorted(lowered & _FORBIDDEN_REQUEST_KEYS)
        if banned:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                f"fetch request must not carry secrets or identity overrides: {banned}",
            )
        returns = list(data.get("returns") or ["html"])
        if "cookies" in returns:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "cookies stay inside the fetch service; use the debug flag, not returns",
            )
        req = cls(
            url=str(data.get("url", "")),
            session_id=str(data.get("session_id", "")),
            wait_for=data.get("wait_for", "challenge_cleared"),
            wait_selector=data.get("wait_selector"),
            returns=returns,
            timeout_s=float(data.get("timeout_s", 60.0)),
            idempotency_key=data.get("idempotency_key"),
            trace=bool(data.get("trace", False)),
            sensitive=bool(data.get("sensitive", False)),
        )
        req.validate()
        return req


@dataclass
class FetchResult:
    ok: bool
    job_id: str
    trace_id: str
    session_id: str
    final_url: str | None = None
    html: str | None = None
    screenshot_png: bytes | None = None
    screenshot_ref: str | None = None
    trace_ref: str | None = None
    cookies: list[Cookie] | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None
    retryable: bool = False
    target_status: int | None = None
    challenge_vendor: str | None = None
    elapsed_ms: int = 0

    @property
    def task_id(self) -> str:
        """兼容旧字段名；对外合同使用 job_id。"""
        return self.job_id

    @classmethod
    def failure(
        cls,
        *,
        job_id: str,
        trace_id: str,
        session_id: str,
        code: ErrorCode,
        message: str,
        elapsed_ms: int = 0,
        target_status: int | None = None,
        screenshot_ref: str | None = None,
        trace_ref: str | None = None,
        challenge_vendor: str | None = None,
    ) -> FetchResult:
        return cls(
            ok=False,
            job_id=job_id,
            trace_id=trace_id,
            session_id=session_id,
            error_code=code,
            error_message=message,
            retryable=is_retryable(code),
            target_status=target_status,
            screenshot_ref=screenshot_ref,
            trace_ref=trace_ref or trace_id,
            challenge_vendor=challenge_vendor,
            elapsed_ms=elapsed_ms,
        )


@dataclass
class Session:
    session_id: str
    account_id: str
    site_id: str
    user_data_dir: str
    proxy: ProxySpec | None = None
    credential_ref: str | None = None
    totp_ref: str | None = None
    imap_ref: str | None = None
    state: SessionState = SessionState.REGISTERED
    last_health_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_active_check_at: datetime | None = None
    last_used_at: datetime | None = None
    cooldown_until: datetime | None = None
    fetch_count: int = 0
    cf_clearance_present: bool = False

    @property
    def egress_id(self) -> str:
        """无代理时出口就是本机当前公网 IP；有代理时用固定 proxy.server。"""
        if self.proxy is None:
            return "direct"
        return self.proxy.server


@dataclass(frozen=True)
class HumanAttachment:
    kind: Literal["screenshot", "qr"]
    png: bytes
    caption: str = ""


@dataclass
class HumanInputRequest:
    request_id: str
    session_id: str
    kind: HumanInputKind
    prompt: str
    timeout_s: float
    job_id: str | None = None
    attachment: HumanAttachment | None = None
    choices: tuple[str, ...] | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class HumanInputResponse:
    request_id: str
    value: str | None = None
    choice_id: str | None = None
    confirmed: bool = False
    timed_out: bool = False
    rejected: bool = False


@dataclass(frozen=True)
class HumanNotice:
    session_id: str
    prompt: str
    attachment: HumanAttachment | None = None


@dataclass
class Credentials:
    """仅在登录调用栈内短暂存在。调用方不得记录字段值。"""

    username: str
    password: str
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class ChallengeDetection:
    vendor: str
    kind: str
    frame_url: str | None = None
    bbox: BBox | None = None
    fail_kind: ChallengeFailKind | None = None


@dataclass
class ChallengeOutcome:
    cleared: bool
    vendor: str
    error_code: ErrorCode | None = None
    message: str | None = None
    fail_kind: ChallengeFailKind | None = None


@dataclass
class LoginOutcome:
    ok: bool
    error_code: ErrorCode | None = None
    message: str | None = None


@dataclass
class Job:
    job_id: str
    request: FetchRequest
    trace_id: str
    state: JobState = JobState.RUNNING
    result: FetchResult | None = None
    human_input: HumanInputRequest | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# 旧名保留给队列骨架，语义等于 Job。
FetchTask = Job


def result_http_status(result: FetchResult) -> int:
    if result.ok or result.error_code is None:
        return 200
    if error_layer(result.error_code).value == "service":
        from stealth_fetch.errors import http_status_for

        return http_status_for(result.error_code)
    return 200
