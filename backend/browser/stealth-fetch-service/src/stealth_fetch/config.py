"""配置。业务代码不区分 local / docker；部署差异留在入口脚本。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from stealth_fetch.errors import ErrorCode, FetchError


@dataclass
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    sync_wait_s: float = 25.0
    data_dir: str = "./data"
    profile_root: str = "./data/profiles"
    proxy: str | None = None
    recycle_after_fetches: int | None = None
    cooldown_s: float = 1800.0
    human_input_timeout_s: float = 180.0
    headed: bool = True
    channel: str = "chrome"
    executable_path: str | None = None

    def validate(self) -> None:
        if not self.headed:
            raise FetchError(ErrorCode.INVALID_REQUEST, "headless is not allowed")
        if self.recycle_after_fetches is not None and self.recycle_after_fetches <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "recycle_after_fetches must be positive")
        if self.sync_wait_s <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "sync_wait_s must be positive")


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg = AppConfig()
    if path is not None and not Path(path).is_file():
        raise FetchError(ErrorCode.INVALID_REQUEST, f"config not found: {path}")
    cfg.validate()
    return cfg
