"""noVNC 按需控制器草图。默认关闭；需要人工介入时再拉起。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class NoVncConfig:
    enabled: bool = False
    bind_host: str = "127.0.0.1"
    port: int = 6080
    password_required: bool = True
    view_only_default: bool = True
    auto_stop_s: float = 300.0
    remote_access: str = "ssh_or_tailscale"


class NoVncController:
    """骨架只记录策略，不真正启动 x11vnc / websockify。"""

    def __init__(self, config: NoVncConfig | None = None) -> None:
        self.config = config or NoVncConfig()
        self.running = False
        self.view_only = self.config.view_only_default

    def start_on_demand(self, *, control: bool = False) -> None:
        if self.config.bind_host != "127.0.0.1":
            raise RuntimeError("noVNC must bind to 127.0.0.1; use SSH tunnel or Tailscale")
        if not self.config.password_required:
            raise RuntimeError("noVNC password is required")
        self.running = True
        self.view_only = not control
        # TODO: 启动 x11vnc + websockify，带密码；control=False 时加 -viewonly。

    def stop(self) -> None:
        self.running = False
        self.view_only = self.config.view_only_default
        # TODO: 停掉 noVNC 进程。超过 auto_stop_s 也应自动 stop。
