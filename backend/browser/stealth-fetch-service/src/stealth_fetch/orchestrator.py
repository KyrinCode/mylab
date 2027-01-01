"""一次 fetch 的编排。骨架实现最短成功路径，供 FakeDriver 测试。"""

from __future__ import annotations

import time
from uuid import uuid4

from stealth_fetch.challenge.cloudflare import CloudflareChallengeHandler
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import (
    FetchRequest,
    FetchResult,
    LaunchSpec,
    SessionState,
)
from stealth_fetch.observability.trace import TraceRecorder
from stealth_fetch.plugin.context import RuntimePluginContext
from stealth_fetch.plugin.registry import PluginRegistry
from stealth_fetch.protocols import BrowserDriver, ChallengeHandler, CredentialStore, HumanInputBroker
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
    ) -> None:
        self.driver = driver
        self.sessions = sessions
        self.plugins = plugins
        self.broker = broker
        self.credentials = credentials
        self.challenges = challenges or [CloudflareChallengeHandler()]
        self.auto_relogin = auto_relogin

    async def fetch(self, request: FetchRequest) -> FetchResult:
        started = time.perf_counter()
        task_id = str(uuid4())
        trace_id = str(uuid4())
        trace = TraceRecorder(trace_id)
        try:
            request.validate()
            async with self.sessions.hold(request.session_id) as session:
                plugin = self.plugins.get(session.site_id)
                spec = LaunchSpec(
                    user_data_dir=session.user_data_dir,
                    proxy=session.proxy,
                    headed=True,
                    no_viewport=True,
                )
                handle = await self.driver.launch(spec)
                try:
                    ctx = RuntimePluginContext(
                        session=session,
                        driver=self.driver,
                        handle=handle,
                        broker=self.broker,
                        credentials=self.credentials,
                    )
                    await plugin.before_fetch(ctx, request)
                    nav = await self.driver.goto(handle, request.url, request.timeout_s)
                    vendor = await self._clear_challenges(handle, request.timeout_s, trace)
                    if not await plugin.is_logged_in(self.driver, handle):
                        if not self.auto_relogin:
                            raise FetchError(ErrorCode.LOGIN_REQUIRED, "session is logged out")
                        session.state = SessionState.LOGGING_IN
                        outcome = await plugin.login(ctx)
                        if not outcome.ok:
                            session.state = SessionState.UNHEALTHY
                            raise FetchError(
                                outcome.error_code or ErrorCode.LOGIN_FAILED,
                                outcome.message or "login failed",
                            )
                        session.state = SessionState.BUSY
                        # TODO: 登录成功后立即 persist profile。
                    html = await self.driver.content(handle) if "html" in request.returns else None
                    screenshot = (
                        await self.driver.screenshot(handle)
                        if "screenshot" in request.returns
                        else None
                    )
                    cookies = (
                        await self.driver.cookies(handle) if "cookies" in request.returns else None
                    )
                    result = FetchResult(
                        ok=True,
                        task_id=task_id,
                        trace_id=trace_id,
                        session_id=request.session_id,
                        final_url=nav.final_url,
                        html=html,
                        screenshot_png=screenshot,
                        cookies=cookies,
                        challenge_vendor=vendor,
                        elapsed_ms=int((time.perf_counter() - started) * 1000),
                    )
                    return await plugin.after_fetch(ctx, result)
                finally:
                    await self.driver.close(handle)
        except FetchError as exc:
            trace.event(exc.code.value)
            return FetchResult(
                ok=False,
                task_id=task_id,
                trace_id=trace_id,
                session_id=request.session_id,
                error_code=exc.code,
                error_message=exc.message,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )

    async def _clear_challenges(
        self, handle: object, timeout_s: float, trace: TraceRecorder
    ) -> str | None:
        ctx = _ChallengeContext(timeout_s, trace.trace_id)
        for handler in self.challenges:
            detection = await handler.detect(self.driver, handle)  # type: ignore[arg-type]
            if detection is None:
                continue
            trace.event(f"challenge:{handler.vendor}")
            outcome = await handler.resolve(self.driver, handle, detection, ctx)  # type: ignore[arg-type]
            if not outcome.cleared:
                raise FetchError(
                    outcome.error_code or ErrorCode.CHALLENGE_FAILED,
                    outcome.message or "challenge failed",
                )
            return handler.vendor
        return None
