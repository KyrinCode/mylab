"""结构化错误码。抓取失败用这些代码表达，不把秘密写进 message。"""

from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_LOCKED = "SESSION_LOCKED"
    SESSION_UNHEALTHY = "SESSION_UNHEALTHY"
    RATE_LIMITED = "RATE_LIMITED"
    NAVIGATION_TIMEOUT = "NAVIGATION_TIMEOUT"
    NAVIGATION_FAILED = "NAVIGATION_FAILED"
    CHALLENGE_DETECTED = "CHALLENGE_DETECTED"
    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    CHALLENGE_UNSUPPORTED = "CHALLENGE_UNSUPPORTED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    LOGIN_FAILED = "LOGIN_FAILED"
    HUMAN_INPUT_TIMEOUT = "HUMAN_INPUT_TIMEOUT"
    HUMAN_INPUT_REJECTED = "HUMAN_INPUT_REJECTED"
    CREDENTIAL_UNAVAILABLE = "CREDENTIAL_UNAVAILABLE"
    DRIVER_FAILED = "DRIVER_FAILED"
    TIMEOUT = "TIMEOUT"
    INTERNAL = "INTERNAL"


class FetchError(Exception):
    """编排器内部抛出的业务错误，最终映射到 FetchResult。"""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
