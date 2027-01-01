"""一次 fetch 的编排。全局一把锁，作业记在内存里。"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

from stealth_fetch.cloudflare import CloudflareChallenge
from stealth_fetch.credentials import CredentialStore
from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError, error_layer
from stealth_fetch.models import FetchRequest, FetchResult, Job, JobState, SessionState
from stealth_fetch.plugins import PluginRegistry, RuntimePluginContext
from stealth_fetch.session import SessionManager

log = logging.getLogger("stealth_fetch")


class FetchService:
    def __init__(
        self,
        *,
        driver: BrowserDriver,
        sessions: SessionManager,
        plugins: PluginRegistry,
        credentials: CredentialStore,
        challenge: CloudflareChallenge | None = None,
        sync_wait_s: float = 25.0,
        human_input_timeout_s: float = 180.0,
    ) -> None:
        self.driver = driver
        self.sessions = sessions
        self.plugins = plugins
        self.credentials = credentials
        self.challenge = challenge or CloudflareChallenge()
        self.sync_wait_s = sync_wait_s
        self.human_input_timeout_s = human_input_timeout_s
        self.jobs: dict[str, Job] = {}
        self._lock = asyncio.Lock()
        self._last_plugin_fetch: dict[str, float] = {}

    def get_job(self, job_id: str) -> Job:
        try:
            return self.jobs[job_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown job: {job_id}") from exc

    def submit_input(self, job_id: str, value: str) -> Job:
        job = self.get_job(job_id)
        if job.state is not JobState.NEEDS_INPUT or job.waiter is None:
            raise FetchError(ErrorCode.INVALID_REQUEST, "job is not waiting for input")
        if not job.waiter.done():
            job.waiter.set_result(value)
        job.state = JobState.RUNNING
        job.human_input = None
        return job

    async def fetch(self, request: FetchRequest) -> Job:
        request.validate()
        job = Job(job_id=str(uuid4()), request=request)
        self.jobs[job.job_id] = job
        asyncio.create_task(self._run(job))
        try:
            await asyncio.wait_for(self._wait_until_settled(job), timeout=self.sync_wait_s)
        except TimeoutError:
            pass
        return job

    async def _wait_until_settled(self, job: Job) -> None:
        while job.state in {JobState.RUNNING, JobState.NEEDS_INPUT}:
            if job.state is JobState.NEEDS_INPUT:
                return
            await asyncio.sleep(0.01)

    async def _run(self, job: Job) -> None:
        started = time.perf_counter()
        request = job.request
        try:
            if self._lock.locked():
                raise FetchError(ErrorCode.SESSION_LOCKED, "another fetch is running")
            async with self._lock:
                result = await self._execute(job)
        except FetchError as exc:
            log.warning("fetch failed job=%s code=%s", job.job_id, exc.code.value)
            result = FetchResult.failure(
                job_id=job.job_id,
                session_id=request.session_id,
                code=exc.code,
                message=exc.message,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                screenshot_ref=f"{job.job_id}.png",
            )
        job.result = result
        if result.ok:
            job.state = JobState.DONE
        elif result.error_code is ErrorCode.HUMAN_INPUT_TIMEOUT:
            job.state = JobState.EXPIRED
        else:
            job.state = JobState.FAILED

    async def _execute(self, job: Job) -> FetchResult:
        started = time.perf_counter()
        request = job.request
        session = self.sessions.get(request.session_id)
        plugin = self.plugins.route(request.url, session.site_id)
        await self._respect_interval(plugin.site_id, plugin.min_interval_s)
        handle = await self.sessions.acquire_browser(session)
        try:
            ctx = RuntimePluginContext(
                session=session,
                driver=self.driver,
                handle=handle,
                credentials=self.credentials,
                job=job,
            )
            nav = await self.driver.goto(handle, request.url, request.timeout_s)
            await self._clear_challenge(handle, request)
            html = await self.driver.content(handle)
            logged_in = plugin.passive_logged_in(final_url=nav.final_url, html=html)
            if logged_in is False or session.state is SessionState.NEEDS_LOGIN:
                self.sessions.mark_needs_login(session)
                outcome = await plugin.login(ctx)
                if not outcome.ok:
                    raise FetchError(
                        outcome.error_code or ErrorCode.LOGIN_REQUIRED,
                        outcome.message or "login failed",
                    )
                self.sessions.mark_ready(session)
                nav = await self.driver.goto(handle, request.url, request.timeout_s)
                await self._clear_challenge(handle, request)
                html = await self.driver.content(handle)
                if plugin.passive_logged_in(final_url=nav.final_url, html=html) is False:
                    raise FetchError(ErrorCode.LOGIN_REQUIRED, "still logged out after login")
            screenshot = await self.driver.screenshot(handle) if request.want_screenshot else None
            session.last_fetch_at = datetime.now(timezone.utc)
            session.fetch_count += 1
            self._last_plugin_fetch[plugin.site_id] = time.monotonic()
            return FetchResult(
                ok=True,
                job_id=job.job_id,
                session_id=session.session_id,
                final_url=nav.final_url,
                html=html,
                screenshot_png=screenshot,
                target_status=nav.status,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
        except FetchError:
            try:
                shot = await self.driver.screenshot(handle)
                log.info("saved failure screenshot for job %s (%d bytes)", job.job_id, len(shot))
            except Exception:
                log.exception("failed to capture screenshot")
            raise
        except Exception as exc:
            raise FetchError(ErrorCode.INTERNAL, str(exc)) from exc
        finally:
            await self.sessions.release_browser(session.session_id)

    async def _respect_interval(self, site_id: str, min_interval_s: float) -> None:
        last = self._last_plugin_fetch.get(site_id)
        if last is None or min_interval_s <= 0:
            return
        wait = min_interval_s - (time.monotonic() - last)
        if wait > 0:
            await asyncio.sleep(wait)

    async def _clear_challenge(self, handle: object, request: FetchRequest) -> None:
        detection = await self.challenge.detect(self.driver, handle)  # type: ignore[arg-type]
        if detection is None:
            return
        outcome = await self.challenge.resolve(self.driver, handle, detection)  # type: ignore[arg-type]
        if outcome.cleared:
            return
        if outcome.fail_kind == "hard" or outcome.error_code is ErrorCode.BLOCKED:
            session = self.sessions.get(request.session_id, check_cooldown=False)
            self.sessions.enter_cooldown(session)
            raise FetchError(ErrorCode.BLOCKED, outcome.message or "blocked")
        await asyncio.sleep(0)  # skeleton: real driver waits before reload
        await self.driver.reload(handle, request.timeout_s)  # type: ignore[arg-type]
        detection = await self.challenge.detect(self.driver, handle)  # type: ignore[arg-type]
        if detection is None:
            return
        outcome = await self.challenge.resolve(self.driver, handle, detection)  # type: ignore[arg-type]
        if outcome.cleared:
            return
        if outcome.fail_kind == "hard" or outcome.error_code is ErrorCode.BLOCKED:
            session = self.sessions.get(request.session_id, check_cooldown=False)
            self.sessions.enter_cooldown(session)
            raise FetchError(ErrorCode.BLOCKED, outcome.message or "blocked")
        raise FetchError(ErrorCode.CHALLENGE_FAILED, outcome.message or "challenge failed")


def job_http_status(job: Job) -> int:
    if job.state in {JobState.RUNNING, JobState.NEEDS_INPUT}:
        return 202
    if job.result and job.result.error_code and error_layer(job.result.error_code).value == "service":
        from stealth_fetch.errors import http_status_for

        return http_status_for(job.result.error_code)
    return 200
