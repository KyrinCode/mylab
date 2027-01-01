"""对外与内部共用的数据模型。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from stealth_fetch.errors import ErrorCode, FetchError, is_retryable

HumanInputKind = Literal["text", "confirm"]
ChallengeFailKind = Literal["soft", "hard"]

_FORBIDDEN_REQUEST_KEYS = frozenset(
    {"password", "passwd", "otp", "cookie", "cookies", "user_agent", "proxy"}
)


class JobState(str, Enum):
    RUNNING = "running"
    NEEDS_INPUT = "needs_input"
    DONE = "done"
    FAILED = "failed"
    EXPIRED = "expired"


class SessionState(str, Enum):
    READY = "ready"
    NEEDS_LOGIN = "needs_login"
    COOLDOWN = "cooldown"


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
class LaunchSpec:
    user_data_dir: str
    proxy: str | None = None
    headed: bool = True
    channel: str = "chrome"
    executable_path: str | None = None
    no_viewport: bool = True


@dataclass
class BrowserHandle:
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
    want_screenshot: bool = False
    timeout_s: float = 60.0

    def validate(self) -> None:
        if not self.url or not self.session_id:
            raise FetchError(ErrorCode.INVALID_REQUEST, "url and session_id are required")
        if self.timeout_s <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "timeout_s must be positive")

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> FetchRequest:
        banned = sorted({str(key).lower() for key in data} & _FORBIDDEN_REQUEST_KEYS)
        if banned:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                f"fetch request must not carry secrets or identity overrides: {banned}",
            )
        req = cls(
            url=str(data.get("url", "")),
            session_id=str(data.get("session_id", "")),
            want_screenshot=bool(data.get("want_screenshot", False)),
            timeout_s=float(data.get("timeout_s", 60.0)),
        )
        req.validate()
        return req


@dataclass
class FetchResult:
    ok: bool
    job_id: str
    session_id: str
    final_url: str | None = None
    html: str | None = None
    screenshot_png: bytes | None = None
    screenshot_ref: str | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None
    retryable: bool = False
    target_status: int | None = None
    elapsed_ms: int = 0

    @classmethod
    def failure(
        cls,
        *,
        job_id: str,
        session_id: str,
        code: ErrorCode,
        message: str,
        elapsed_ms: int = 0,
        target_status: int | None = None,
        screenshot_ref: str | None = None,
    ) -> FetchResult:
        return cls(
            ok=False,
            job_id=job_id,
            session_id=session_id,
            error_code=code,
            error_message=message,
            retryable=is_retryable(code),
            target_status=target_status,
            screenshot_ref=screenshot_ref,
            elapsed_ms=elapsed_ms,
        )


@dataclass
class Session:
    session_id: str
    account_id: str
    site_id: str
    user_data_dir: str
    credential_ref: str | None = None
    state: SessionState = SessionState.READY
    cooldown_until: datetime | None = None
    last_fetch_at: datetime | None = None
    fetch_count: int = 0


@dataclass
class HumanInputRequest:
    kind: HumanInputKind
    prompt: str
    timeout_s: float
    screenshot_png: bytes | None = None


@dataclass
class Credentials:
    username: str
    password: str
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class ChallengeDetection:
    kind: str
    bbox: BBox | None = None
    fail_kind: ChallengeFailKind | None = None


@dataclass
class ChallengeOutcome:
    cleared: bool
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
    state: JobState = JobState.RUNNING
    result: FetchResult | None = None
    human_input: HumanInputRequest | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    waiter: asyncio.Future[str] | None = field(default=None, repr=False)
