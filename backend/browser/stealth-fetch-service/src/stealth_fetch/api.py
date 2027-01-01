"""HTTP 接口。默认用标准库服务，绑定 127.0.0.1，要求 bearer token。"""

from __future__ import annotations

import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from stealth_fetch.errors import ErrorCode, FetchError, http_status_for
from stealth_fetch.models import FetchRequest, Job, JobState
from stealth_fetch.orchestrator import FetchService, job_http_status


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


class FetchHttpServer:
    def __init__(self, service: FetchService, host: str = "127.0.0.1", port: int = 8080) -> None:
        if host != "127.0.0.1":
            raise FetchError(ErrorCode.INVALID_REQUEST, "API must bind to 127.0.0.1")
        self.service = service
        self.host = host
        self.port = port
        self.token = api_token()
        self._loop = asyncio.new_event_loop()
        self._httpd: ThreadingHTTPServer | None = None

    def serve_forever(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self.service.start())
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler)
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
        self._loop.run_until_complete(self.service.stop())

    def run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()


def _make_handler(server: FetchHttpServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def _dispatch(self, method: str) -> None:
            try:
                self._authorize()
                status, body = server.run(_route(server.service, method, self.path, self._read_json()))
            except FetchError as exc:
                status, body = http_status_for(exc.code), {"error_code": exc.code.value, "error": exc.message}
            except Exception as exc:
                status, body = 500, {"error_code": ErrorCode.INTERNAL.value, "error": str(exc)}
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorize(self) -> None:
            header = self.headers.get("Authorization", "")
            if header != f"Bearer {server.token}":
                raise FetchError(ErrorCode.UNAUTHORIZED, "missing or invalid bearer token")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

    return Handler


async def _route(
    service: FetchService, method: str, path: str, body: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    parsed = urlparse(path)
    parts = [item for item in parsed.path.split("/") if item]
    if method == "GET" and parts == ["healthz"]:
        return 200, {"status": "ok"}
    if method == "POST" and parts == ["v1", "fetch"]:
        job = await service.fetch(FetchRequest.from_mapping(body))
        return job_http_status(job), job_payload(job)
    if method == "GET" and parts == ["v1", "jobs"]:
        jobs = service.list_jobs(JobState.NEEDS_INPUT)
        return 200, {"jobs": [job_payload(job) for job in jobs]}
    if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "jobs"]:
        job = service.get_job(parts[2])
        return job_http_status(job), job_payload(job)
    if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "jobs"] and parts[3] == "input":
        job = service.submit_input(parts[2], str(body.get("input_request_id", "")), str(body.get("value", "")))
        return 200, job_payload(job)
    if method == "POST" and parts == ["v1", "sessions"]:
        session = service.sessions.register(str(body.get("session_id", "")), str(body.get("site_id", "")))
        return 200, _session_payload(session)
    if method == "GET" and parts == ["v1", "sessions"]:
        return 200, {"sessions": [_session_payload(item) for item in service.sessions.list()]}
    if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "sessions"]:
        return 200, _session_payload(service.sessions.get(parts[2], check_cooldown=False))
    raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown route {method} {path}")


def _session_payload(session: Any) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "site_id": session.site_id,
        "state": session.state.value,
        "cooldown_until": None if session.cooldown_until is None else session.cooldown_until.isoformat(),
        "consecutive_failures": session.consecutive_failures,
    }


def create_app(service: FetchService | None = None) -> Any:
    return {"service": service, "routes": ("POST /v1/fetch", "GET /v1/jobs/{id}", "POST /v1/jobs/{id}/input")}
