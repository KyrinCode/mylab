"""给爬虫应用用的薄 HTTP 客户端。"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any


class FetchClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        timeout_s: float = 30.0,
        token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.token = token if token is not None else os.environ.get("STEALTH_FETCH_TOKEN", "")

    def fetch(self, url: str, session_id: str, *, want_screenshot: bool = False) -> dict[str, Any]:
        status, body = self._request(
            "POST",
            "/v1/fetch",
            {"url": url, "session_id": session_id, "want_screenshot": want_screenshot},
        )
        if status == 202 and body.get("state") != "needs_input":
            return self.wait(str(body["job_id"]))
        return body

    def wait(self, job_id: str, *, poll_s: float = 0.5, timeout_s: float = 300.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            _, body = self._request("GET", f"/v1/jobs/{job_id}")
            if body.get("state") in {"succeeded", "failed", "needs_input"}:
                return body
            time.sleep(poll_s)
        raise TimeoutError(f"job {job_id} did not finish")

    def submit_input(self, job_id: str, input_request_id: str, value: str) -> dict[str, Any]:
        _, body = self._request(
            "POST",
            f"/v1/jobs/{job_id}/input",
            {"input_request_id": input_request_id, "value": value},
        )
        return body

    def list_needs_input(self) -> list[dict[str, Any]]:
        _, body = self._request("GET", "/v1/jobs")
        return list(body.get("jobs") or [])

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            body = json.loads(raw) if raw else {"error": str(exc)}
            return exc.code, body
