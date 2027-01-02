"""对外与内部共用的数据模型。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from stealth_fetch.errors import ErrorCode, FetchError, is_retryable

HumanInputKind = Literal["text", "confirm"]
ChallengeKind = Literal["interstitial", "widget", "hard_block"]

_FORBIDDEN_REQUEST_KEYS = frozenset(
    {"password", "passwd", "otp", "cookie", "cookies", "user_agent", "proxy"}
)


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    NEEDS_INPUT = "needs_input"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class SessionState(str, Enum):
    READY = "ready"
    NEEDS_LOGIN = "needs_login"
    COOLDOWN = "cooldown"


class LoginState(str, Enum):
    LOGGED_IN = "logged_in"
    LOGGED_OUT = "logged_out"
    UNKNOWN = "unknown"


class ChallengeResult(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    NONE = "none"


_JOB_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.FAILED}),
    JobState.RUNNING: frozenset({JobState.NEEDS_INPUT, JobState.SUCCEEDED, JobState.FAILED}),
    JobState.NEEDS_INPUT: frozenset({JobState.RUNNING, JobState.FAILED}),
    JobState.SUCCEEDED: frozenset(),
    JobState.FAILED: frozenset(),
}


def transition_job(job: Job, new_state: JobState) -> None:
    allowed = _JOB_TRANSITIONS[job.state]
    if new_state not in allowed:
        raise FetchError(
            ErrorCode.INTERNAL,
            f"illegal job transition {job.state.value} -> {new_state.value}",
        )
    job.state = new_state
    job.updated_at = datetime.now(timezone.utc)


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
    iframe_wait_s: float = 12.0
    outcome_wait_s: float = 25.0
    poll_s: float = 0.4
    min_box_px: float = 20.0
    offset_from_left_px: float = 30.0
    bezier_steps_min: int = 18
    bezier_steps_max: int = 28
    step_jitter_ms_min: int = 8
    step_jitter_ms_max: int = 25
    pre_press_ms_min: int = 80
    pre_press_ms_max: int = 200
    press_ms_min: int = 60
    press_ms_max: int = 120
    control_jitter_px: float = 60.0


@dataclass(frozen=True)
class LaunchSpec:
    user_data_dir: str
    proxy: str | None = None
    headed: bool = True
    channel: str = "chrome"
    executable_path: str | None = None
    no_viewport: bool = True
    chromium_sandbox: bool = True


@dataclass
class BrowserHandle:
    session_id: str
    driver_name: str
    raw: Any = None


@dataclass
class PageHandle:
    page_id: str
    raw: Any = None


@dataclass(frozen=True)
class NavigationInfo:
    final_url: str
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    content_type: str = "text/html"


@dataclass
class AttemptStats:
    attempts: int = 1
    challenge_seen: bool = False
    challenge_outcome: str = ChallengeResult.NONE.value
    relogged: bool = False


@dataclass
class FetchRequest:
    url: str
    session_id: str
    want_screenshot: bool = False
    timeout_s: float = 60.0
    wait_for: str | None = None
    wait_timeout_s: float = 15.0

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
            wait_for=data.get("wait_for"),
            wait_timeout_s=float(data.get("wait_timeout_s", 15.0)),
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
    error_code: ErrorCode | None = None
    error_message: str | None = None
    retryable: bool = False
    target_status: int | None = None
    login_state: str | None = None
    stats: AttemptStats = field(default_factory=AttemptStats)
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
        login_state: str | None = None,
        stats: AttemptStats | None = None,
    ) -> FetchResult:
        return cls(
            ok=False,
            job_id=job_id,
            session_id=session_id,
            error_code=code,
            error_message=message,
            retryable=is_retryable(code),
            target_status=target_status,
            login_state=login_state,
            stats=stats or AttemptStats(),
            elapsed_ms=elapsed_ms,
        )


@dataclass
class Session:
    session_id: str
    site_id: str
    user_data_dir: str
    credential_ref: str | None = None
    state: SessionState = SessionState.READY
    cooldown_until: datetime | None = None
    consecutive_failures: int = 0
    last_success_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    fetch_count: int = 0


@dataclass
class HumanInputRequest:
    input_request_id: str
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
    kind: ChallengeKind
    bbox: BBox | None = None


@dataclass
class LoginOutcome:
    ok: bool
    reason: str | None = None


@dataclass
class Job:
    job_id: str
    request: FetchRequest
    site_id: str
    state: JobState = JobState.QUEUED
    result: FetchResult | None = None
    human_input: HumanInputRequest | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    waiter: asyncio.Future[str] | None = field(default=None, repr=False)
    settled: asyncio.Event | None = field(default=None, repr=False)
