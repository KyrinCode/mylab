"""FastAPI HTTP 接口。与作业队列、单 worker 共用同一个 asyncio 事件循环。"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse

from stealth_fetch.config import AppConfig, load_config
from stealth_fetch.credentials import LocalCredentialStore
from stealth_fetch.driver import PatchrightDriver
from stealth_fetch.errors import ErrorCode, FetchError, http_status_for
from stealth_fetch.models import FetchRequest, Job, JobState
from stealth_fetch.orchestrator import FetchService, job_http_status
from stealth_fetch.plugins import load_plugins
from stealth_fetch.session import SessionManager


def api_token() -> str:
    token = os.environ.get("STEALTH_FETCH_TOKEN", "")
    if not token:
        raise FetchError(ErrorCode.INVALID_REQUEST, "STEALTH_FETCH_TOKEN is required")
    return token


def job_payload(job: Job) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "job_id": job.job_id,
        "state": job.state.value,
        "session_id": job.request.session_id,
    }
    if job.human_input is not None:
        payload["input"] = {
            "input_request_id": job.human_input.input_request_id,
            "kind": job.human_input.kind,
            "prompt": job.human_input.prompt,
        }
    if job.result is not None:
        result = job.result
        payload["result"] = {
            "ok": result.ok,
            "final_url": result.final_url,
            "html": result.html,
            "target_status": result.target_status,
            "login_state": result.login_state,
            "error_code": None if result.error_code is None else result.error_code.value,
            "error_message": result.error_message,
            "retryable": result.retryable,
            "stats": {
                "attempts": result.stats.attempts,
                "challenge_seen": result.stats.challenge_seen,
                "challenge_outcome": result.stats.challenge_outcome,
                "relogged": result.stats.relogged,
            },
        }
    return payload


def session_payload(session: Any) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "site_id": session.site_id,
        "state": session.state.value,
        "cooldown_until": None if session.cooldown_until is None else session.cooldown_until.isoformat(),
        "consecutive_failures": session.consecutive_failures,
    }


def build_service(config: AppConfig | None = None) -> FetchService:
    cfg = config or load_config()
    driver = PatchrightDriver()
    sessions = SessionManager(
        driver,
        profile_root=cfg.profile_root,
        state_path=cfg.state_path,
        recycle_after_fetches=cfg.recycle_after_fetches,
        cooldown_s=cfg.cooldown_s,
        proxy=cfg.proxy,
        headed=cfg.headed,
        channel=cfg.channel,
        executable_path=cfg.executable_path,
        chromium_sandbox=cfg.chromium_sandbox,
    )
    return FetchService(
        driver=driver,
        sessions=sessions,
        plugins=load_plugins(cfg.sites_dir, cfg.extra_sites_dirs),
        credentials=LocalCredentialStore(cfg.credentials_path),
        sync_wait_s=cfg.sync_wait_s,
        human_input_timeout_s=cfg.human_input_timeout_s,
        fetch_timeout_s=cfg.fetch_timeout_s,
        job_ttl_s=cfg.job_ttl_s,
        queue_size=cfg.queue_size,
        max_body_bytes=cfg.max_body_bytes,
    )


def create_app(service: FetchService | None = None) -> FastAPI:
    resolved = service or build_service()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await resolved.start()
        try:
            yield
        finally:
            await resolved.stop()

    app = FastAPI(lifespan=lifespan)
    app.state.service = resolved

    @app.exception_handler(FetchError)
    async def _fetch_error(_request: Request, exc: FetchError) -> JSONResponse:
        return JSONResponse(
            status_code=http_status_for(exc.code),
            content={"error_code": exc.code.value, "error": exc.message},
        )

    async def require_token(authorization: str | None = Header(default=None)) -> None:
        if authorization != f"Bearer {api_token()}":
            raise FetchError(ErrorCode.UNAUTHORIZED, "missing or invalid bearer token")

    def svc(request: Request) -> FetchService:
        return request.app.state.service

    @app.get("/healthz")
    async def healthz(_: None = Depends(require_token)) -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/fetch")
    async def fetch(body: dict[str, Any], request: Request, _: None = Depends(require_token)) -> JSONResponse:
        job = await svc(request).fetch(FetchRequest.from_mapping(body))
        return JSONResponse(status_code=job_http_status(job), content=job_payload(job))

    @app.get("/v1/jobs")
    async def list_jobs(request: Request, _: None = Depends(require_token)) -> dict[str, Any]:
        jobs = svc(request).list_jobs(JobState.NEEDS_INPUT)
        return {"jobs": [job_payload(job) for job in jobs]}

    @app.get("/v1/jobs/{job_id}")
    async def get_job(job_id: str, request: Request, _: None = Depends(require_token)) -> JSONResponse:
        job = svc(request).get_job(job_id)
        return JSONResponse(status_code=job_http_status(job), content=job_payload(job))

    @app.post("/v1/jobs/{job_id}/input")
    async def submit_input(
        job_id: str, body: dict[str, Any], request: Request, _: None = Depends(require_token)
    ) -> dict[str, Any]:
        job = svc(request).submit_input(
            job_id, str(body.get("input_request_id", "")), str(body.get("value", ""))
        )
        return job_payload(job)

    @app.post("/v1/sessions")
    async def create_session(
        body: dict[str, Any], request: Request, _: None = Depends(require_token)
    ) -> dict[str, Any]:
        session = svc(request).sessions.register(str(body.get("session_id", "")), str(body.get("site_id", "")))
        return session_payload(session)

    @app.get("/v1/sessions")
    async def list_sessions(request: Request, _: None = Depends(require_token)) -> dict[str, Any]:
        return {"sessions": [session_payload(item) for item in svc(request).sessions.list()]}

    @app.get("/v1/sessions/{session_id}")
    async def get_session(
        session_id: str, request: Request, _: None = Depends(require_token)
    ) -> dict[str, Any]:
        return session_payload(svc(request).sessions.get(session_id, check_cooldown=False))

    return app
