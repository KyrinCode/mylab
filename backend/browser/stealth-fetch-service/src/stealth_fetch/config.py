"""配置 schema。第一期用 dataclass；接入 FastAPI 后再换成 Pydantic 亦可。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stealth_fetch.errors import ErrorCode, FetchError


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    public_base_url: str = "http://127.0.0.1:8080"


@dataclass
class RuntimeConfig:
    mode: str = "linux_xvfb"
    display: str = ":99"
    worker_count: int = 1
    data_dir: str = "./data"


@dataclass
class BrowserConfig:
    driver: str = "patchright"
    channel: str = "chrome"
    executable_path: str | None = None
    headed: bool = True
    no_viewport: bool = True
    chrome_args_policy: str = "patchright_default_only"


@dataclass
class SessionsConfig:
    auto_relogin: bool = True
    health_check_on_fetch: bool = True
    profile_root: str = "./data/profiles"


@dataclass
class QueueConfig:
    backend: str = "memory"
    max_retries: int = 1
    default_timeout_s: float = 60.0


@dataclass
class HumanInputConfig:
    broker: str = "terminal"
    default_timeout_s: float = 180.0
    novnc_enabled: bool = False
    novnc_url: str | None = None


@dataclass
class CredentialsConfig:
    backend: str = "env"


@dataclass
class RateLimitConfig:
    default_per_minute: int = 6
    per_site: dict[str, int] = field(default_factory=dict)


@dataclass
class ObservabilityConfig:
    log_level: str = "info"
    screenshot_on_failure: bool = True
    trace_dir: str = "./data/traces"


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    sessions: SessionsConfig = field(default_factory=SessionsConfig)
    queue: QueueConfig = field(default_factory=QueueConfig)
    human_input: HumanInputConfig = field(default_factory=HumanInputConfig)
    credentials: CredentialsConfig = field(default_factory=CredentialsConfig)
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)

    def validate(self) -> None:
        if not self.browser.headed:
            raise FetchError(ErrorCode.INVALID_REQUEST, "headless is not allowed for stealth fetch")
        if self.browser.chrome_args_policy != "patchright_default_only":
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "custom Chrome args / UA policy is not allowed",
            )
        if self.runtime.worker_count != 1:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "worker_count > 1 is designed but not enabled in phase 1",
            )
        if self.runtime.mode not in {"linux_xvfb", "macos_offscreen", "headed_debug"}:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown runtime.mode: {self.runtime.mode}")


def load_config(path: str | Path | None = None) -> AppConfig:
    """加载配置。骨架不引入 PyYAML：无 path 时返回默认值；有 path 时只确认文件存在。"""
    cfg = AppConfig()
    if path is not None:
        target = Path(path)
        if not target.is_file():
            raise FetchError(ErrorCode.INVALID_REQUEST, f"config not found: {target}")
        # TODO: 评审通过后用 PyYAML / Pydantic 解析文件并覆盖默认值。
        _ = target.read_text(encoding="utf-8")
    cfg.validate()
    return cfg


def config_from_mapping(data: dict[str, Any]) -> AppConfig:
    """测试用：只读取本阶段关心的开关。"""
    cfg = AppConfig()
    browser = data.get("browser") or {}
    runtime = data.get("runtime") or {}
    if "headed" in browser:
        cfg.browser.headed = bool(browser["headed"])
    if "chrome_args_policy" in browser:
        cfg.browser.chrome_args_policy = str(browser["chrome_args_policy"])
    if "worker_count" in runtime:
        cfg.runtime.worker_count = int(runtime["worker_count"])
    cfg.validate()
    return cfg
