"""配置。业务代码不区分 local / docker。"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from stealth_fetch.errors import ErrorCode, FetchError


@dataclass
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    sync_wait_s: float = 25.0
    data_dir: str = "./data"
    profile_root: str = "./data/profiles"
    state_path: str = "./data/state.sqlite"
    proxy: str | None = None
    recycle_after_fetches: int | None = None
    cooldown_s: float = 1800.0
    human_input_timeout_s: float = 180.0
    fetch_timeout_s: float = 90.0
    job_ttl_s: float = 3600.0
    queue_size: int = 32
    max_body_bytes: int = 5_000_000
    headed: bool = True
    channel: str = "chrome"
    executable_path: str | None = None
    credentials_path: str | None = None
    sites_dir: str = "./sites"
    chromium_sandbox: bool = True
    extra_sites_dirs: list[str] = field(default_factory=list)

    def validate(self) -> None:
        if self.host != "127.0.0.1":
            raise FetchError(ErrorCode.INVALID_REQUEST, "API must bind to 127.0.0.1")
        if not self.headed:
            raise FetchError(ErrorCode.INVALID_REQUEST, "headless is not allowed")
        if self.recycle_after_fetches is not None and self.recycle_after_fetches <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "recycle_after_fetches must be positive")
        if self.sync_wait_s <= 0 or self.queue_size <= 0 or self.job_ttl_s <= 0:
            raise FetchError(ErrorCode.INVALID_REQUEST, "sync_wait_s, queue_size and job_ttl_s must be positive")


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg = AppConfig()
    if path is None:
        cfg.validate()
        return cfg
    target = Path(path)
    if not target.is_file():
        raise FetchError(ErrorCode.INVALID_REQUEST, f"config not found: {target}")
    raw = _parse_yaml(target.read_text(encoding="utf-8"))
    known = {item.name for item in fields(AppConfig)}
    for key, value in raw.items():
        if key not in known:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown config key: {key}")
        setattr(cfg, key, value)
    cfg.validate()
    return cfg


def _parse_yaml(text: str) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError:
        return _parse_simple_yaml(text)
    loaded = yaml.safe_load(text) or {}
    if not isinstance(loaded, dict):
        raise FetchError(ErrorCode.INVALID_REQUEST, "config root must be a mapping")
    return loaded


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """无 PyYAML 时解析扁平 key: value。"""
    data: dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if ":" not in line:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"invalid config line: {raw_line}")
        key, value = line.split(":", 1)
        data[key.strip()] = _coerce(value.strip())
    return data


def _coerce(value: str) -> Any:
    if value in {"", "null", "Null", "~"}:
        return None
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        return value.strip("'\"")
