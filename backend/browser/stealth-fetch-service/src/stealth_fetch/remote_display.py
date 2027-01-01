"""远程显示控制器草图。

local 模式不需要 VNC。docker 模式按需启动 x11vnc；noVNC 仅作为可选的浏览器查看入口。
"""

from __future__ import annotations

from dataclasses import dataclass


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
    macos_screen_sharing_url: str = "vnc://localhost:5900"


class RemoteDisplayController:
    """骨架只记录策略，不真正启动 x11vnc / websockify。"""

    def __init__(self, config: RemoteDisplayConfig | None = None) -> None:
        self.config = config or RemoteDisplayConfig()
        self.vnc_running = False
        self.novnc_running = False
        self.view_only = self.config.view_only_default

    def start_on_demand(self, *, control: bool = False, with_novnc: bool = False) -> None:
        if self.config.bind_host != "127.0.0.1":
            raise RuntimeError("remote display must bind to 127.0.0.1; use SSH tunnel or Tailscale")
        if not self.config.password_required:
            raise RuntimeError("VNC password is required")
        self.vnc_running = True
        self.novnc_running = with_novnc and self.config.novnc_enabled
        self.view_only = not control
        # TODO: docker 模式启动 x11vnc -localhost -rfbauth ... [-viewonly]
        # TODO: 仅当 with_novnc 时再启动 websockify，供手机或其他设备用浏览器查看。

    def stop(self) -> None:
        self.vnc_running = False
        self.novnc_running = False
        self.view_only = self.config.view_only_default
        # TODO: 停掉 VNC / noVNC。超过 auto_stop_s 也应自动 stop。
