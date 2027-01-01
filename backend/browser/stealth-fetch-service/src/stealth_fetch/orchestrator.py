"""一次 fetch 的编排。骨架实现最短成功路径，供 FakeDriver 测试。"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from uuid import uuid4

from stealth_fetch.challenge.cloudflare import CloudflareChallengeHandler
from stealth_fetch.errors import ErrorCode, FetchError, error_layer
from stealth_fetch.models import (
    FetchRequest,
    FetchResult,
    LaunchSpec,
    SessionState,
)
from stealth_fetch.observability.trace import TraceRecorder
from stealth_fetch.plugin.context import RuntimePluginContext
from stealth_fetch.plugin.registry import PluginRegistry
from stealth_fetch.plugin.scope import assert_navigation_domain, assert_request_domain
from stealth_fetch.protocols import BrowserDriver, ChallengeHandler, CredentialStore, HumanInputBroker
from stealth_fetch.session.browser_pool import BrowserPool
from stealth_fetch.session.manager import SessionManager


class _ChallengeContext:
    def __init__(self, timeout_s: float, trace_id: str) -> None:
        self.remaining_timeout_s = timeout_s
        self.trace_id = trace_id

    async def ask_human_takeover(self, prompt: str, timeout_s: float) -> bool:
        _ = (prompt, timeout_s)
        return False


class FetchOrchestrator:
    def __init__(
        self,
        *,
        driver: BrowserDriver,
        sessions: SessionManager,
        plugins: PluginRegistry,
        broker: HumanInputBroker,
        credentials: CredentialStore,
        challenges: list[ChallengeHandler] | None = None,
        auto_relogin: bool = True,
        debug_return_cookies: bool = False,
        idle_active_check_minutes: float = 30.0,
        soft_fail_retries: int = 1,
        browser_pool: BrowserPool | None = None,
    ) -> None:
        self.driver = driver
        self.sessions = sessions
        self.plugins = plugins
        self.broker = broker
        self.credentials = credentials
        self.challenges = challenges or [CloudflareChallengeHandler()]
        self.auto_relogin = auto_relogin
        self.debug_return_cookies = debug_return_cookies
        self.idle_active_check_minutes = idle_active_check_minutes
        self.soft_fail_retries = soft_fail_retries
        self.browser_pool = browser_pool or BrowserPool(driver)

    async def fetch(self, request: FetchRequest) -> FetchResult:
        started = time.perf_counter()
        job_id = str(uuid4())
        trace_id = str(uuid4())
        trace = TraceRecorder(trace_id)
        session_id = request.session_id
        acquired = False
        try:
            request.validate()
            async with self.sessions.hold(session_id) as session:
                plugin = self.plugins.route(request.url, session.site_id)
                assert_request_domain(request.url, plugin.allowed_domains)
                spec = LaunchSpec(
                    user_data_dir=session.user_data_dir,
                    proxy=session.proxy,
                    headed=True,
                    no_viewport=True,
                )
                handle = await self.browser_pool.acquire(session, spec)
                acquired = True
                ctx = RuntimePluginContext(
                    session=session,
                    plugin=plugin,
                    driver=self.driver,
                    handle=handle,
                    broker=self.broker,
                    credentials=self.credentials,
                )
                await plugin.before_fetch(ctx, request)
                if self.sessions.needs_active_check(
                    session,
                    idle_minutes=self.idle_active_check_minutes,
                    sensitive=request.sensitive,
                ):
                    # TODO: 主动检查应打开账户页，而不是复用当前业务页。
                    if not await plugin.is_logged_in(self.driver, handle):
                        await self._relogin_or_raise(session, plugin, ctx)
                    session.last_active_check_at = datetime.now(timezone.utc)

                nav = await self.driver.goto(handle, request.url, request.timeout_s)
                vendor = await self._clear_challenges(handle, request.timeout_s, trace, session)
                nav_url = await self.driver.current_url(handle)
                assert_navigation_domain(nav_url, plugin.allowed_domains)
                html = await self.driver.content(handle)
                passive = plugin.passive_logged_in(final_url=nav.final_url, html=html)
                if passive is False:
                    await self._relogin_or_raise(session, plugin, ctx)
                    nav = await self.driver.goto(handle, request.url, request.timeout_s)
                    vendor = await self._clear_challenges(
                        handle, request.timeout_s, trace, session
                    )
                    nav_url = await self.driver.current_url(handle)
                    assert_navigation_domain(nav_url, plugin.allowed_domains)
                    html = await self.driver.content(handle)
                    if plugin.passive_logged_in(final_url=nav.final_url, html=html) is False:
                        raise FetchError(ErrorCode.LOGIN_REQUIRED, "still logged out after login")

                screenshot = (
                    await self.driver.screenshot(handle)
                    if "screenshot" in request.returns
                    else None
                )
                cookies = await self.driver.cookies(handle) if self.debug_return_cookies else None
                session.last_ok_at = datetime.now(timezone.utc)
                session.last_used_at = session.last_ok_at
                session.fetch_count += 1
                result = FetchResult(
                    ok=True,
                    job_id=job_id,
                    trace_id=trace_id,
                    session_id=session_id,
                    final_url=nav.final_url,
                    html=html if "html" in request.returns else None,
                    screenshot_png=screenshot,
                    cookies=cookies,
                    challenge_vendor=vendor,
                    target_status=nav.status,
                    trace_ref=trace_id,
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                )
                return await plugin.after_fetch(ctx, result)
        except FetchError as exc:
            trace.event(exc.code.value)
            result = FetchResult.failure(
                job_id=job_id,
                trace_id=trace_id,
                session_id=session_id,
                code=exc.code,
                message=exc.message,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                screenshot_ref=f"{trace_id}.png",
            )
            if error_layer(exc.code).value == "service":
                return result
            return result
        finally:
            if acquired:
                await self.browser_pool.release(session_id)

    async def _relogin_or_raise(self, session: object, plugin: object, ctx: object) -> None:
        if not self.auto_relogin:
            raise FetchError(ErrorCode.LOGIN_REQUIRED, "session is logged out")
        session.state = SessionState.LOGGING_IN  # type: ignore[attr-defined]
        outcome = await plugin.login(ctx)  # type: ignore[attr-defined]
        if not outcome.ok:
            session.state = SessionState.UNHEALTHY  # type: ignore[attr-defined]
            raise FetchError(
                outcome.error_code or ErrorCode.LOGIN_FAILED,
                outcome.message or "login failed",
            )
        session.state = SessionState.BUSY  # type: ignore[attr-defined]
        # TODO: 登录成功后立即 persist profile。

    async def _clear_challenges(
        self, handle: object, timeout_s: float, trace: TraceRecorder, session: object
    ) -> str | None:
        ctx = _ChallengeContext(timeout_s, trace.trace_id)
        attempts = 0
        while True:
            handled = False
            for handler in self.challenges:
                detection = await handler.detect(self.driver, handle)  # type: ignore[arg-type]
                if detection is None:
                    continue
                handled = True
                trace.event(f"challenge:{handler.vendor}:{detection.kind}")
                outcome = await handler.resolve(self.driver, handle, detection, ctx)  # type: ignore[arg-type]
                if outcome.cleared:
                    return handler.vendor
                if outcome.fail_kind == "hard" or outcome.error_code == ErrorCode.BLOCKED:
                    await self.sessions.enter_cooldown(
                        session,  # type: ignore[arg-type]
                        reason=outcome.message or "hard block",
                    )
                    # TODO: 经 Broker notify 所有者。
                    raise FetchError(ErrorCode.BLOCKED, outcome.message or "blocked")
                attempts += 1
                if attempts <= self.soft_fail_retries:
                    # TODO: wait + reload。骨架只再 detect 一次。
                    break
                raise FetchError(
                    outcome.error_code or ErrorCode.CHALLENGE_FAILED,
                    outcome.message or "challenge failed",
                )
            if not handled:
                return None
