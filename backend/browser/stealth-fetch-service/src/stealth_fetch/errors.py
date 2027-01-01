"""两层错误：服务层走 HTTP 状态，目标层走 200 + ok:false。"""

from __future__ import annotations

from enum import Enum


class ErrorLayer(str, Enum):
    SERVICE = "service"
    TARGET = "target"


class ErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    INPUT_CONFLICT = "INPUT_CONFLICT"
    SESSION_COOLDOWN = "SESSION_COOLDOWN"
    OVERLOADED = "OVERLOADED"
    INTERNAL = "INTERNAL"

    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    BLOCKED = "BLOCKED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    TIMEOUT = "TIMEOUT"
    NAVIGATION_ERROR = "NAVIGATION_ERROR"
    HUMAN_INPUT_TIMEOUT = "HUMAN_INPUT_TIMEOUT"
    PLUGIN_ERROR = "PLUGIN_ERROR"
    BROWSER_CRASHED = "BROWSER_CRASHED"
    UNSUPPORTED_CONTENT = "UNSUPPORTED_CONTENT"


SERVICE_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.INPUT_CONFLICT: 409,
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
        ErrorCode.PLUGIN_ERROR,
        ErrorCode.BROWSER_CRASHED,
        ErrorCode.UNSUPPORTED_CONTENT,
    }
)

RETRYABLE = frozenset(
    {
        ErrorCode.SESSION_COOLDOWN,
        ErrorCode.OVERLOADED,
        ErrorCode.INTERNAL,
        ErrorCode.CHALLENGE_FAILED,
        ErrorCode.TIMEOUT,
        ErrorCode.NAVIGATION_ERROR,
        ErrorCode.BROWSER_CRASHED,
    }
)


def error_layer(code: ErrorCode) -> ErrorLayer:
    if code in SERVICE_HTTP_STATUS:
        return ErrorLayer.SERVICE
    return ErrorLayer.TARGET


def http_status_for(code: ErrorCode) -> int:
    return SERVICE_HTTP_STATUS.get(code, 200)


def is_retryable(code: ErrorCode) -> bool:
    return code in RETRYABLE


class FetchError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = error_layer(code)
        self.retryable = is_retryable(code)


class PluginError(Exception):
    """站点插件自己抛出的错误，映射为 PLUGIN_ERROR。"""
