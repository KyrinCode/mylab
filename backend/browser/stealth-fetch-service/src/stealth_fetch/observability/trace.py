"""结构化追踪与脱敏。骨架只提供最小实现。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SECRET_KEYS = re.compile(
    r"(password|passwd|otp|totp|cookie|authorization|secret|token)",
    re.IGNORECASE,
)


def redact(message: str) -> str:
    """粗粒度脱敏。后续应改成结构化字段过滤，而不是扫字符串。"""
    if _SECRET_KEYS.search(message):
        return "[redacted]"
    return message


@dataclass
class TraceRecorder:
    trace_id: str
    events: list[str] = field(default_factory=list)
    failure_screenshot: bytes | None = None

    def event(self, name: str) -> None:
        self.events.append(redact(name))

    def on_failure(self, screenshot_png: bytes | None) -> None:
        self.failure_screenshot = screenshot_png
