"""两层错误：服务层走 HTTP 状态，目标层走 200 + ok:false。"""

from __future__ import annotations

from enum import Enum


class ErrorLayer(str, Enum):
    SERVICE = "service"
    TARGET = "target"


class ErrorCode(str, Enum):
    # 服务层
    INVALID_REQUEST = "INVALID_REQUEST"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_LOCKED = "SESSION_LOCKED"
    SESSION_COOLDOWN = "SESSION_COOLDOWN"
    OVERLOADED = "OVERLOADED"
    RATE_LIMITED = "RATE_LIMITED"
    CREDENTIAL_UNAVAILABLE = "CREDENTIAL_UNAVAILABLE"
    DOMAIN_NOT_ALLOWED = "DOMAIN_NOT_ALLOWED"
    INTERNAL = "INTERNAL"

    # 目标层
    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    CHALLENGE_UNSUPPORTED = "CHALLENGE_UNSUPPORTED"
    BLOCKED = "BLOCKED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    LOGIN_FAILED = "LOGIN_FAILED"
    HUMAN_INPUT_TIMEOUT = "HUMAN_INPUT_TIMEOUT"
    HUMAN_INPUT_REJECTED = "HUMAN_INPUT_REJECTED"
    NAVIGATION_ERROR = "NAVIGATION_ERROR"
    DOMAIN_ESCAPE = "DOMAIN_ESCAPE"
    TIMEOUT = "TIMEOUT"
    DRIVER_FAILED = "DRIVER_FAILED"
    SESSION_UNHEALTHY = "SESSION_UNHEALTHY"


SERVICE_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.SESSION_NOT_FOUND: 400,
    ErrorCode.SESSION_LOCKED: 409,
    ErrorCode.SESSION_COOLDOWN: 409,
    ErrorCode.OVERLOADED: 503,
    ErrorCode.RATE_LIMITED: 503,
    ErrorCode.CREDENTIAL_UNAVAILABLE: 503,
    ErrorCode.DOMAIN_NOT_ALLOWED: 400,
    ErrorCode.INTERNAL: 500,
}

TARGET_RETRYABLE: dict[ErrorCode, bool] = {
    ErrorCode.CHALLENGE_FAILED: True,
    ErrorCode.CHALLENGE_UNSUPPORTED: False,
    ErrorCode.BLOCKED: False,
    ErrorCode.LOGIN_REQUIRED: False,
    ErrorCode.LOGIN_FAILED: False,
    ErrorCode.HUMAN_INPUT_TIMEOUT: False,
    ErrorCode.HUMAN_INPUT_REJECTED: False,
    ErrorCode.NAVIGATION_ERROR: True,
    ErrorCode.DOMAIN_ESCAPE: False,
    ErrorCode.TIMEOUT: True,
    ErrorCode.DRIVER_FAILED: True,
    ErrorCode.SESSION_UNHEALTHY: False,
}


def error_layer(code: ErrorCode) -> ErrorLayer:
    if code in SERVICE_HTTP_STATUS:
        return ErrorLayer.SERVICE
    return ErrorLayer.TARGET


def http_status_for(code: ErrorCode) -> int:
    """服务层返回对应 HTTP 状态；目标层一律 200，由 body.ok 表达结果。"""
    return SERVICE_HTTP_STATUS.get(code, 200)


def is_retryable(code: ErrorCode) -> bool:
    if error_layer(code) is ErrorLayer.SERVICE:
        return code in {
            ErrorCode.SESSION_LOCKED,
            ErrorCode.SESSION_COOLDOWN,
            ErrorCode.OVERLOADED,
            ErrorCode.RATE_LIMITED,
            ErrorCode.CREDENTIAL_UNAVAILABLE,
            ErrorCode.INTERNAL,
        }
    return TARGET_RETRYABLE.get(code, False)


class FetchError(Exception):
    """编排器内部错误。API 层按 error_layer 映射成 HTTP 或 FetchResult。"""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = error_layer(code)
        self.retryable = is_retryable(code)
