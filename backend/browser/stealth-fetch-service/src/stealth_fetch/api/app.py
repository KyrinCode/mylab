"""HTTP 草图。

安装了 FastAPI 时创建真正的应用对象；否则返回说明性 stub，保证包可导入。
路由合同见 DESIGN.md 第 7 节。内部一律是 Job。
"""

from __future__ import annotations

from typing import Any


def create_app() -> Any:
    try:
        from fastapi import FastAPI
    except ImportError:
        return _StubApp()

    app = FastAPI(title="stealth-fetch-service", version="0.1.0")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "skeleton"}

    # TODO: POST /v1/fetch  同步便利接口：等到 sync_wait_s，否则 202 + job_id
    # TODO: POST /v1/jobs, GET /v1/jobs/{job_id}  needs_input 时带 HumanInputRequest
    # TODO: POST /v1/sessions, GET /v1/sessions/{id}, POST /v1/sessions/{id}/login
    # TODO: POST /v1/human-input/{request_id}
    # TODO: 服务层错误映射 400/409/503/500；目标层 200 + ok:false
    return app


class _StubApp:
    """未安装 FastAPI 时的占位，避免骨架测试引入 Web 依赖。"""

    title = "stealth-fetch-service-stub"

    def routes(self) -> tuple[str, ...]:
        return (
            "GET /healthz",
            "POST /v1/fetch",
            "POST /v1/jobs",
            "GET /v1/jobs/{job_id}",
            "POST /v1/sessions",
            "GET /v1/sessions/{session_id}",
            "POST /v1/sessions/{session_id}/login",
            "POST /v1/human-input/{request_id}",
        )
