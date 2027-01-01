"""Stealth fetch service：用可信浏览器身份获取原始页面。

本包是设计骨架。编排器可在 FakeDriver 上跑通最短路径；
Patchright 真驱动与 HTTP 服务留待评审后的后续阶段。
"""

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import (
    FetchRequest,
    FetchResult,
    HumanInputRequest,
    HumanInputResponse,
    Job,
    Session,
)

__all__ = [
    "ErrorCode",
    "FetchError",
    "FetchRequest",
    "FetchResult",
    "HumanInputRequest",
    "HumanInputResponse",
    "Job",
    "Session",
]

__version__ = "0.1.0"
