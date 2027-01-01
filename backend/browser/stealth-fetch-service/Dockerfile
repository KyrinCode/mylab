# 草图：评审用，不是已验证的生产镜像。
# 需要 headed Google Chrome + Xvfb。可选 noVNC 在后续阶段再加。
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DISPLAY=:99

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gnupg \
        python3 \
        python3-pip \
        python3-venv \
        xvfb \
        fonts-liberation \
        libnss3 \
        libatk-bridge2.0-0 \
        libgtk-3-0 \
        libx11-xcb1 \
        libgbm1 \
        libasound2 \
    && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub \
        | gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] http://dl.google.com/linux/chrome/deb/ stable main" \
        > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

# 默认路径已有 Chrome stable 时，使用 channel="chrome"，不必 patchright install chrome。
# 若改用非默认路径，在配置里设置 browser.executable_path。

WORKDIR /app
COPY pyproject.toml README.md DESIGN.md ./
COPY src ./src
COPY plugins ./plugins
COPY config.example.yaml ./
COPY deploy/entrypoint.sh /entrypoint.sh

RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -e ".[api,browser]"

ENV PATH="/opt/venv/bin:$PATH"
EXPOSE 8080
# noVNC 若启用，另暴露内网端口，不要对公网裸开。

ENTRYPOINT ["/entrypoint.sh"]
