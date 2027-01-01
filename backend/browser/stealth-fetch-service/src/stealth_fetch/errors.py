"""两层错误：服务层走 HTTP 状态，目标层走 200 + ok:false。"""

from __future__ import annotations

from enum import Enum


class ErrorLayer(str, Enum):
    SERVICE = "service"
    TARGET = "target"


class ErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    SESSION_LOCKED = "SESSION_LOCKED"
    SESSION_COOLDOWN = "SESSION_COOLDOWN"
    OVERLOADED = "OVERLOADED"
    INTERNAL = "INTERNAL"

    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    BLOCKED = "BLOCKED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    TIMEOUT = "TIMEOUT"
    NAVIGATION_ERROR = "NAVIGATION_ERROR"
    HUMAN_INPUT_TIMEOUT = "HUMAN_INPUT_TIMEOUT"


SERVICE_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.SESSION_LOCKED: 409,
    ErrorCode.SESSION_COOLDOWN: 409,
    ErrorCode.OVERLOADED: 503,
    ErrorCode.INTERNAL: 500,
}

TARGET_CODES = frozenset(
    {
        ErrorCode.CHALLENGE_FAILED,
        ErrorCode.BLOCKED,
        ErrorCode.LOGIN_REQUIRED,
        ErrorCode.TIMEOUT,
        ErrorCode.NAVIGATION_ERROR,
        ErrorCode.HUMAN_INPUT_TIMEOUT,
    }
)

RETRYABLE = frozenset(
    {
        ErrorCode.SESSION_LOCKED,
        ErrorCode.SESSION_COOLDOWN,
        ErrorCode.OVERLOADED,
        ErrorCode.INTERNAL,
        ErrorCode.CHALLENGE_FAILED,
        ErrorCode.TIMEOUT,
        ErrorCode.NAVIGATION_ERROR,
    }
)


def normalize(code: ErrorCode) -> ErrorCode:
    if code in SERVICE_HTTP_STATUS or code in TARGET_CODES:
        return code
    return ErrorCode.INTERNAL


def error_layer(code: ErrorCode) -> ErrorLayer:
    code = normalize(code)
    if code in SERVICE_HTTP_STATUS:
        return ErrorLayer.SERVICE
    return ErrorLayer.TARGET


def http_status_for(code: ErrorCode) -> int:
    return SERVICE_HTTP_STATUS.get(normalize(code), 200)


def is_retryable(code: ErrorCode) -> bool:
    return normalize(code) in RETRYABLE


class FetchError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        code = normalize(code)
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = error_layer(code)
        self.retryable = is_retryable(code)
