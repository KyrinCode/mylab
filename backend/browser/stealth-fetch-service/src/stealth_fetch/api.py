"""HTTP 草图。未安装 FastAPI 时仍可导入。"""

from __future__ import annotations

from typing import Any


def create_app(service: Any | None = None) -> Any:
    try:
        from fastapi import FastAPI
    except ImportError:
        return _StubApp()

    app = FastAPI(title="stealth-fetch-service", version="0.1.0")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "skeleton"}

    # TODO: POST /v1/fetch, GET /v1/jobs/{id}, POST /v1/jobs/{id}/input
    _ = service
    return app


class _StubApp:
    title = "stealth-fetch-service-stub"

    def routes(self) -> tuple[str, ...]:
        return (
            "GET /healthz",
            "POST /v1/fetch",
            "GET /v1/jobs/{job_id}",
            "POST /v1/jobs/{job_id}/input",
        )
