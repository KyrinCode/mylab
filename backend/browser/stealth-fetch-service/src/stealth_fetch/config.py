"""配置 schema。第一期用 dataclass；接入 FastAPI 后再换成 Pydantic 亦可。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import RunMode


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    public_base_url: str = "http://127.0.0.1:8080"
    sync_wait_s: float = 25.0


@dataclass
class RuntimeConfig:
    mode: str = RunMode.LOCAL.value
    display: str = ":99"
    worker_count: int = 1
    data_dir: str = "./data"
    hide_window: bool = False


@dataclass
class BrowserConfig:
    driver: str = "patchright"
    channel: str = "chrome"
    executable_path: str | None = None
    headed: bool = True
    no_viewport: bool = True
    chrome_args_policy: str = "patchright_default_only"
    recycle_after_fetches: int | None = None


@dataclass
class SessionsConfig:
    auto_relogin: bool = True
    passive_login_check: bool = True
    idle_active_check_minutes: float = 30.0
    profile_root: str = "./data/profiles"
    cooldown_s: float = 1800.0
    one_profile_per_session: bool = True


@dataclass
class QueueConfig:
    backend: str = "memory"
    default_timeout_s: float = 60.0


@dataclass
class ChallengeConfig:
    soft_fail_retries: int = 1
    soft_fail_wait_s: float = 3.0


@dataclass
class HumanInputConfig:
    broker: str = "terminal"
    default_timeout_s: float = 180.0


@dataclass
class RemoteDisplayConfig:
    vnc_enabled: bool = False
    novnc_enabled: bool = False
    bind_host: str = "127.0.0.1"
    vnc_port: int = 5900
    novnc_port: int = 6080
    password_required: bool = True
    view_only_default: bool = True
    auto_stop_s: float = 300.0
    remote_access: str = "ssh_or_tailscale"


@dataclass
class CredentialsConfig:
    backend: str = "env"


@dataclass
class EgressConfig:
    proxy_pool_enabled: bool = False


@dataclass
class RateLimitConfig:
    default_per_minute: int = 6
    per_site: dict[str, int] = field(default_factory=dict)


@dataclass
class DebugConfig:
    return_cookies: bool = False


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
    challenge: ChallengeConfig = field(default_factory=ChallengeConfig)
    human_input: HumanInputConfig = field(default_factory=HumanInputConfig)
    remote_display: RemoteDisplayConfig = field(default_factory=RemoteDisplayConfig)
    credentials: CredentialsConfig = field(default_factory=CredentialsConfig)
    egress: EgressConfig = field(default_factory=EgressConfig)
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    debug: DebugConfig = field(default_factory=DebugConfig)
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
        if self.runtime.mode not in {RunMode.LOCAL.value, RunMode.DOCKER.value}:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown runtime.mode: {self.runtime.mode}")
        if self.runtime.hide_window:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "macOS window-position args are untested and must stay off",
            )
        if not self.sessions.passive_login_check:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "passive login check cannot be disabled; skipping it can return logged-out pages as valid",
            )
        if self.challenge.soft_fail_retries < 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "soft_fail_retries must be >= 0")
        if self.browser.recycle_after_fetches is not None and self.browser.recycle_after_fetches <= 0:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "browser.recycle_after_fetches must be positive when enabled",
            )
        if not self.sessions.one_profile_per_session:
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "each site account / session must keep its own persistent profile",
            )
        if self.remote_display.bind_host != "127.0.0.1":
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "remote display must bind to 127.0.0.1; remote access uses SSH tunnel or Tailscale",
            )
        if not self.remote_display.password_required:
            raise FetchError(ErrorCode.INVALID_REQUEST, "VNC password is required")
        if self.runtime.mode == RunMode.LOCAL.value and (
            self.remote_display.vnc_enabled or self.remote_display.novnc_enabled
        ):
            raise FetchError(
                ErrorCode.INVALID_REQUEST,
                "local mode uses the Mac screen and does not start VNC",
            )
        if self.debug.return_cookies and self.runtime.mode == RunMode.DOCKER.value:
            # 允许，但仍默认关闭；这里只提醒调用方这是调试开关。
            pass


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
    debug = data.get("debug") or {}
    sessions = data.get("sessions") or {}
    if "headed" in browser:
        cfg.browser.headed = bool(browser["headed"])
    if "chrome_args_policy" in browser:
        cfg.browser.chrome_args_policy = str(browser["chrome_args_policy"])
    if "worker_count" in runtime:
        cfg.runtime.worker_count = int(runtime["worker_count"])
    if "mode" in runtime:
        cfg.runtime.mode = str(runtime["mode"])
    if "hide_window" in runtime:
        cfg.runtime.hide_window = bool(runtime["hide_window"])
    if "return_cookies" in debug:
        cfg.debug.return_cookies = bool(debug["return_cookies"])
    if "passive_login_check" in sessions:
        cfg.sessions.passive_login_check = bool(sessions["passive_login_check"])
    cfg.validate()
    return cfg
