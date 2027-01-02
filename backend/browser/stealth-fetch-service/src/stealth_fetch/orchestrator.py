"""单 worker 作业队列。API 只入队和等待。"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

from stealth_fetch.cloudflare import CloudflareChallenge
from stealth_fetch.credentials import CredentialStore
from stealth_fetch.driver import BrowserCrash, BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError, PluginError, error_layer, http_status_for
from stealth_fetch.models import (
    AttemptStats,
    ChallengeResult,
    FetchRequest,
    FetchResult,
    Job,
    JobState,
    LoginState,
    NavigationInfo,
    SessionState,
    transition_job,
)
from stealth_fetch.plugins import PluginRegistry, RuntimePluginContext, resolve_login_state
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
        fetch_timeout_s: float = 90.0,
        job_ttl_s: float = 3600.0,
        queue_size: int = 32,
        max_body_bytes: int = 5_000_000,
    ) -> None:
        self.driver = driver
        self.sessions = sessions
        self.plugins = plugins
        self.credentials = credentials
        self.challenge = challenge or CloudflareChallenge()
        self.sync_wait_s = sync_wait_s
        self.human_input_timeout_s = human_input_timeout_s
        self.fetch_timeout_s = fetch_timeout_s
        self.job_ttl_s = job_ttl_s
        self.queue_size = queue_size
        self.max_body_bytes = max_body_bytes
        self.jobs: dict[str, Job] = {}
        self._queued: list[str] = []
        self._next_allowed: dict[str, float] = {}
        self._wake = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._worker_task is None:
            self._stopping = False
            self._worker_task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._worker_task is not None:
            await self._worker_task
            self._worker_task = None
        await self.sessions.close_all()

    def get_job(self, job_id: str) -> Job:
        self._cleanup()
        try:
            return self.jobs[job_id]
        except KeyError as exc:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown job: {job_id}") from exc

    def list_jobs(self, state: JobState | None = None) -> list[Job]:
        self._cleanup()
        jobs = list(self.jobs.values())
        if state is not None:
            jobs = [job for job in jobs if job.state is state]
        return jobs

    def submit_input(self, job_id: str, input_request_id: str, value: str) -> Job:
        job = self.get_job(job_id)
        current = job.human_input
        if (
            job.state is not JobState.NEEDS_INPUT
            or job.waiter is None
            or current is None
            or current.input_request_id != input_request_id
        ):
            raise FetchError(ErrorCode.INPUT_CONFLICT, "input_request_id mismatch or stale")
        if job.waiter.done():
            raise FetchError(ErrorCode.INPUT_CONFLICT, "input already submitted")
        job.waiter.set_result(value)
        return job

    async def fetch(self, request: FetchRequest) -> Job:
        if self._worker_task is None:
            raise FetchError(ErrorCode.INTERNAL, "worker is not running")
        request.validate()
        session = self.sessions.get(request.session_id)
        self.plugins.bind(request.url, session.site_id)
        self._cleanup()
        active = [job for job in self.jobs.values() if job.state in {JobState.QUEUED, JobState.RUNNING, JobState.NEEDS_INPUT}]
        if len(active) >= self.queue_size:
            raise FetchError(ErrorCode.OVERLOADED, "job queue is full")
        job = Job(
            job_id=str(uuid4()),
            request=request,
            site_id=session.site_id,
            settled=asyncio.Event(),
        )
        self.jobs[job.job_id] = job
        self._queued.append(job.job_id)
        self._wake.set()
        try:
            await asyncio.wait_for(self._wait_until_sync_boundary(job), timeout=self.sync_wait_s)
        except TimeoutError:
            pass
        return job

    async def _wait_until_sync_boundary(self, job: Job) -> None:
        while job.state in {JobState.QUEUED, JobState.RUNNING}:
            assert job.settled is not None
            job.settled.clear()
            if job.state not in {JobState.QUEUED, JobState.RUNNING}:
                return
            await job.settled.wait()

    async def _worker(self) -> None:
        while not self._stopping:
            job = self._pick_job()
            if job is None:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=0.05)
                except TimeoutError:
                    pass
                continue
            self._queued.remove(job.job_id)
            await self._run(job)

    def _pick_job(self) -> Job | None:
        now = time.monotonic()
        for job_id in self._queued:
            job = self.jobs[job_id]
            ready_at = self._next_allowed.get(job.site_id, 0.0)
            if ready_at <= now:
                return job
        return None

    async def _run(self, job: Job) -> None:
        started = time.perf_counter()
        transition_job(job, JobState.RUNNING)
        self._signal(job)
        try:
            result = await asyncio.wait_for(self._execute_with_retry(job), timeout=self.fetch_timeout_s)
        except Exception as exc:
            code, message = map_exception(exc)
            log.warning("fetch failed job=%s code=%s", job.job_id, code.value)
            result = FetchResult.failure(
                job_id=job.job_id,
                session_id=job.request.session_id,
                code=code,
                message=message,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
            try:
                session = self.sessions.get(job.request.session_id, check_cooldown=False)
                self.sessions.mark_failure(session)
            except FetchError:
                pass
        job.result = result
        plugin = self.plugins.get(job.site_id)
        self._next_allowed[job.site_id] = time.monotonic() + max(plugin.min_interval_s, 0.0)
        transition_job(job, JobState.SUCCEEDED if result.ok else JobState.FAILED)
        self._signal(job)

    async def _execute_with_retry(self, job: Job) -> FetchResult:
        try:
            return await self._execute(job)
        except BrowserCrash:
            await self.sessions.mark_browser_unhealthy(job.request.session_id)
            try:
                return await self._execute(job)
            except BrowserCrash as exc:
                raise FetchError(ErrorCode.BROWSER_CRASHED, str(exc)) from exc

    async def _execute(self, job: Job) -> FetchResult:
        started = time.perf_counter()
        request = job.request
        stats = AttemptStats()
        session = self.sessions.get(request.session_id)
        plugin = self.plugins.bind(request.url, session.site_id)
        handle = await self.sessions.acquire_browser(session)
        page = await self.driver.new_page(handle)
        try:
            ctx = RuntimePluginContext(
                session=session,
                driver=self.driver,
                page=page,
                credentials=self.credentials,
                job=job,
                human_input_timeout_s=self.human_input_timeout_s,
            )
            nav = await self.driver.goto(page, request.url, request.timeout_s)
            self._ensure_html(nav)
            nav = await self._after_nav(page, request, nav, stats)
            html = await self._read_html(page)
            login_state = resolve_login_state(plugin, nav.final_url, html)
            if login_state is not LoginState.LOGGED_IN or session.state is SessionState.NEEDS_LOGIN:
                self.sessions.mark_needs_login(session)
                try:
                    outcome = await plugin.login(ctx)
                except FetchError:
                    raise
                except Exception as exc:
                    raise PluginError(str(exc)) from exc
                if not outcome.ok:
                    raise FetchError(ErrorCode.LOGIN_REQUIRED, outcome.reason or "login failed")
                stats.relogged = True
                nav = await self.driver.goto(page, request.url, request.timeout_s)
                self._ensure_html(nav)
                nav = await self._after_nav(page, request, nav, stats)
                html = await self._read_html(page)
                login_state = resolve_login_state(plugin, nav.final_url, html)
                if login_state is not LoginState.LOGGED_IN:
                    raise FetchError(ErrorCode.LOGIN_REQUIRED, "still logged out after login")
                self.sessions.mark_ready(session)
            screenshot = await self.driver.screenshot(page) if request.want_screenshot else None
            session.fetch_count += 1
            self.sessions.mark_ready(session)
            return FetchResult(
                ok=True,
                job_id=job.job_id,
                session_id=session.session_id,
                final_url=nav.final_url,
                html=html,
                screenshot_png=screenshot,
                target_status=nav.status,
                login_state=login_state.value,
                stats=stats,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
        finally:
            await self.driver.close_page(page)
            await self.sessions.release_browser(session.session_id)

    async def _after_nav(
        self, page: object, request: FetchRequest, nav: NavigationInfo, stats: AttemptStats
    ) -> NavigationInfo:
        if request.wait_for:
            await self.driver.wait_for_selector(page, request.wait_for, request.wait_timeout_s)  # type: ignore[arg-type]
        outcome = await self._clear_challenge(page, nav, stats)
        if outcome is ChallengeResult.BLOCKED:
            session = self.sessions.get(request.session_id, check_cooldown=False)
            self.sessions.enter_cooldown(session)
            raise FetchError(ErrorCode.BLOCKED, "cloudflare blocked")
        if outcome is ChallengeResult.FAILED:
            raise FetchError(ErrorCode.CHALLENGE_FAILED, "challenge not cleared")
        if outcome is ChallengeResult.PASSED:
            latest = await self.driver.latest_navigation(page)  # type: ignore[arg-type]
            if latest is None:
                nav = NavigationInfo(
                    final_url=await self.driver.current_url(page),  # type: ignore[arg-type]
                    status=None,
                    headers={},
                    content_type=nav.content_type,
                )
            else:
                nav = latest
        return nav

    async def _clear_challenge(
        self, page: object, nav: NavigationInfo, stats: AttemptStats
    ) -> ChallengeResult:
        detection = await self.challenge.detect(self.driver, page, nav)  # type: ignore[arg-type]
        if detection is None:
            return ChallengeResult.NONE
        stats.challenge_seen = True
        result = await self.challenge.resolve(self.driver, page, detection, nav)  # type: ignore[arg-type]
        if result is ChallengeResult.PASSED:
            stats.challenge_outcome = result.value
            return result
        if result is ChallengeResult.BLOCKED:
            stats.challenge_outcome = result.value
            return result
        stats.attempts = 2
        await self.driver.reload(page, 30.0)  # type: ignore[arg-type]
        detection = await self.challenge.detect(self.driver, page, nav)  # type: ignore[arg-type]
        if detection is None:
            stats.challenge_outcome = ChallengeResult.PASSED.value
            return ChallengeResult.PASSED
        result = await self.challenge.resolve(self.driver, page, detection, nav)  # type: ignore[arg-type]
        stats.challenge_outcome = result.value
        return result

    def _ensure_html(self, nav: NavigationInfo) -> None:
        if nav.content_type and "html" not in nav.content_type.lower():
            raise FetchError(ErrorCode.UNSUPPORTED_CONTENT, f"unsupported content type: {nav.content_type}")

    async def _read_html(self, page: object) -> str:
        html = await self.driver.content(page)  # type: ignore[arg-type]
        if len(html.encode("utf-8")) > self.max_body_bytes:
            raise FetchError(ErrorCode.UNSUPPORTED_CONTENT, "body exceeds max_body_bytes")
        return html

    def _cleanup(self) -> None:
        now = datetime.now(timezone.utc)
        expired = [
            job_id
            for job_id, job in self.jobs.items()
            if job.state in {JobState.SUCCEEDED, JobState.FAILED}
            and (now - job.updated_at).total_seconds() > self.job_ttl_s
        ]
        for job_id in expired:
            self.jobs.pop(job_id, None)

    def _signal(self, job: Job) -> None:
        if job.settled is not None:
            job.settled.set()


def map_exception(exc: BaseException) -> tuple[ErrorCode, str]:
    if isinstance(exc, FetchError):
        return exc.code, exc.message
    if isinstance(exc, PluginError):
        return ErrorCode.PLUGIN_ERROR, str(exc)
    if isinstance(exc, BrowserCrash):
        return ErrorCode.BROWSER_CRASHED, str(exc)
    if isinstance(exc, TimeoutError):
        return ErrorCode.TIMEOUT, "fetch timed out"
    return ErrorCode.INTERNAL, str(exc)


def job_http_status(job: Job) -> int:
    if job.state in {JobState.QUEUED, JobState.RUNNING, JobState.NEEDS_INPUT}:
        return 202
    if job.result and job.result.error_code and error_layer(job.result.error_code).value == "service":
        return http_status_for(job.result.error_code)
    return 200
