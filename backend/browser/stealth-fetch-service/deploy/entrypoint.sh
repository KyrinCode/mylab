#!/bin/sh
# 草图：启动虚拟显示后再拉起服务。骨架阶段服务进程尚未实现。
set -eu

DISPLAY_NUM="${DISPLAY#:}"
Xvfb ":${DISPLAY_NUM}" -screen 0 1920x1080x24 -ac +extension GLX +render -noreset &
XVFB_PID=$!

cleanup() {
  kill "$XVFB_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# docker 模式按需启动远程显示。默认关闭。
# VNC 只发布到 127.0.0.1:5900，macOS 用 Finder ⌘K 打开 vnc://localhost:5900。
# 必须设密码；默认 view-only；远程访问走 SSH tunnel 或 Tailscale。
# noVNC 仅在需要用手机或其他设备的浏览器查看时再开，默认关闭。
# if [ "${REMOTE_DISPLAY_ON_DEMAND:-false}" = "true" ]; then
#   x11vnc -display ":${DISPLAY_NUM}" -localhost -rfbauth /run/vnc.pass -viewonly -rfbport 5900 &
#   if [ "${NOVNC_ENABLED:-false}" = "true" ]; then
#     websockify --web /usr/share/novnc 127.0.0.1:6080 localhost:5900 &
#   fi
# fi

echo "stealth-fetch-service skeleton: Chrome+Xvfb image sketch only" >&2
echo "P1 实现后在此启动: uvicorn stealth_fetch.api.app:app --host 0.0.0.0 --port 8080" >&2
# 保持容器可检查；真正服务起来后改为 exec uvicorn ...
wait "$XVFB_PID"
