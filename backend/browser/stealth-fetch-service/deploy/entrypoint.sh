#!/bin/sh
# Docker 部署入口：Xvfb + 可选 x11vnc。业务代码不处理显示。
set -eu

DISPLAY_NUM="${DISPLAY#:}"
Xvfb ":${DISPLAY_NUM}" -screen 0 1920x1080x24 -ac +extension GLX +render -noreset &
XVFB_PID=$!

cleanup() {
  kill "$XVFB_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 需要看屏幕时由部署打开。只绑 127.0.0.1:5900，必须设密码。
# macOS: Finder ⌘K → vnc://localhost:5900
# if [ "${VNC_ENABLED:-false}" = "true" ]; then
#   x11vnc -display ":${DISPLAY_NUM}" -localhost -rfbauth /run/vnc.pass -rfbport 5900 &
# fi

# API 只绑 127.0.0.1。需要 STEALTH_FETCH_TOKEN。
# uvicorn --factory stealth_fetch.api:create_app --host 127.0.0.1 --port 8080
wait "$XVFB_PID"
