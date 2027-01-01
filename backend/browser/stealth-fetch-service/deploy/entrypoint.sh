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

# 可选：x11vnc + noVNC。默认关闭，避免把已登录浏览器暴露出去。
# if [ "${NOVNC_ENABLED:-false}" = "true" ]; then
#   x11vnc -display ":${DISPLAY_NUM}" -forever -shared -rfbport 5900 &
#   websockify --web /usr/share/novnc 6080 localhost:5900 &
# fi

echo "stealth-fetch-service skeleton: Chrome+Xvfb image sketch only" >&2
echo "P1 实现后在此启动: uvicorn stealth_fetch.api.app:app --host 0.0.0.0 --port 8080" >&2
# 保持容器可检查；真正服务起来后改为 exec uvicorn ...
wait "$XVFB_PID"
