"""对外与内部共用的数据模型。使用 dataclass，避免骨架强依赖 Pydantic。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from stealth_fetch.errors import ErrorCode, FetchError

ReturnKind = Literal["html", "screenshot", "cookies"]
WaitForKind = Literal["none", "load", "network_idle", "selector", "challenge_cleared"]
HumanInputKind = Literal["otp", "sms", "text", "choice", "image", "confirm"]

_ALLOWED_RETURNS = frozenset({"html", "screenshot", "cookies"})
_ALLOWED_WAIT = frozenset({"none", "load", "network_idle", "selector", "challenge_cleared"})
_FORBIDDEN_REQUEST_KEYS = frozenset(
    {"password", "passwd", "otp", "cookie", "cookies", "user_agent", "proxy"}
)


class SessionState(str, Enum):
    REGISTERED = "registered"
    LAUNCHING = "launching"
    READY = "ready"
    BUSY = "busy"
    CHALLENGING = "challenging"
    EXPIRED = "expired"
    LOGGING_IN = "logging_in"
    AWAITING_HUMAN = "awaiting_human"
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
        req = cls(
            url=str(data.get("url", "")),
            session_id=str(data.get("session_id", "")),
            wait_for=data.get("wait_for", "challenge_cleared"),
            wait_selector=data.get("wait_selector"),
            returns=list(data.get("returns") or ["html"]),
            timeout_s=float(data.get("timeout_s", 60.0)),
            idempotency_key=data.get("idempotency_key"),
            trace=bool(data.get("trace", False)),
        )
        req.validate()
        return req


@dataclass
class FetchResult:
    ok: bool
    task_id: str
    trace_id: str
    session_id: str
    final_url: str | None = None
    html: str | None = None
    screenshot_png: bytes | None = None
    cookies: list[Cookie] | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None
    challenge_vendor: str | None = None
    elapsed_ms: int = 0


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
    cf_clearance_present: bool = False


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


@dataclass
class ChallengeOutcome:
    cleared: bool
    vendor: str
    error_code: ErrorCode | None = None
    message: str | None = None


@dataclass
class LoginOutcome:
    ok: bool
    error_code: ErrorCode | None = None
    message: str | None = None


@dataclass
class FetchTask:
    task_id: str
    request: FetchRequest
    trace_id: str
