"""精简骨架测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from plugins.sample_site import SampleSitePlugin
from stealth_fetch.api import create_app
from stealth_fetch.cloudflare import turnstile_click_point
from stealth_fetch.config import load_config
from stealth_fetch.credentials import LocalCredentialStore
from stealth_fetch.driver import FakeDriver, PatchrightDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BBox, Credentials, FetchRequest, FrameInfo, JobState, Session
from stealth_fetch.orchestrator import FetchService
from stealth_fetch.plugins import PluginRegistry
from stealth_fetch.session import BrowserHealth, SessionManager


def test_imports_and_config() -> None:
    import stealth_fetch

    assert stealth_fetch.__version__ == "0.1.0"
    assert PatchrightDriver.name == "patchright"
    assert create_app() is not None
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert cfg.headed is True
    assert cfg.recycle_after_fetches is None
    assert cfg.proxy is None


def test_request_rejects_secrets() -> None:
    with pytest.raises(FetchError) as exc:
        FetchRequest.from_mapping(
            {"url": "https://sample.test/", "session_id": "s1", "password": "nope"}
        )
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_turnstile_click_point() -> None:
    assert turnstile_click_point(BBox(0, 0, 10, 10)) is None
    point = turnstile_click_point(BBox(100, 50, 65, 65))
    assert point is not None
    assert point.x == 130
    assert point.y == 82.5


def test_fetch_html() -> None:
    html = "<html><body data-logged-in>ok</body></html>"
    job = asyncio.run(_fetch(html=html))
    assert job.state is JobState.DONE
    assert job.result is not None
    assert job.result.ok is True
    assert job.result.html == html
    assert job.result.final_url == "https://sample.test/home"


def test_cloudflare_click() -> None:
    html = "<html><body data-logged-in>cleared</body></html>"
    frames = [
        FrameInfo(
            url="https://challenges.cloudflare.com/cdn-cgi/challenge",
            bbox=BBox(10, 20, 65, 40),
        )
    ]
    driver = FakeDriver(html=html, frames=frames)
    job = asyncio.run(_fetch(html=html, driver=driver))
    assert job.result is not None and job.result.ok
    assert driver.clicks[0].x == 40
    assert driver.clicks[0].y == 40


def test_hard_block_cools_down() -> None:
    html = "<html><body>Sorry, you have been blocked. Error 1020</body></html>"
    driver = FakeDriver(html=html)
    sessions = _sessions(driver)
    job = asyncio.run(_fetch(html=html, driver=driver, sessions=sessions))
    assert job.result is not None
    assert job.result.error_code is ErrorCode.BLOCKED
    assert sessions.get("s1", check_cooldown=False).state.value == "cooldown"


def test_login_asks_human() -> None:
    html = "<html><body data-login-form>login</body></html>"
    plugin = _LoginAwarePlugin()

    async def _run() -> None:
        service, driver = _service(html=html, plugin=plugin)
        task = asyncio.create_task(
            service.fetch(FetchRequest(url="https://sample.test/home", session_id="s1"))
        )
        job = None
        for _ in range(50):
            await asyncio.sleep(0.01)
            if service.jobs:
                job = next(iter(service.jobs.values()))
                if job.state is JobState.NEEDS_INPUT:
                    break
        assert job is not None and job.state is JobState.NEEDS_INPUT
        service.submit_input(job.job_id, "123456")
        finished = await task
        for _ in range(50):
            if finished.state is JobState.DONE:
                break
            await asyncio.sleep(0.01)
        assert finished.state is JobState.DONE
        assert driver.html and "data-logged-in" in driver.html

    asyncio.run(_run())


def test_browser_resident_and_relaunch() -> None:
    html = "<html><body data-logged-in>ok</body></html>"
    driver = FakeDriver(html=html)
    sessions = _sessions(driver)

    async def _run() -> None:
        service, _ = _service(html=html, driver=driver, sessions=sessions)
        req = FetchRequest(url="https://sample.test/home", session_id="s1")
        first = await service.fetch(req)
        await _await_done(first)
        second = await service.fetch(req)
        await _await_done(second)
        assert first.state is JobState.DONE and second.state is JobState.DONE
        driver.alive = False
        await sessions.mark_browser_unhealthy("s1")
        third = await service.fetch(req)
        await _await_done(third)
        assert third.state is JobState.DONE

    asyncio.run(_run())
    assert len(driver.launched) == 2
    assert sessions.health_of("s1") is BrowserHealth.HEALTHY


def test_domain_route_and_unique_profile() -> None:
    plugins = PluginRegistry()
    plugins.register(SampleSitePlugin())
    assert plugins.route("https://accounts.sample.test/login", "sample").site_id == "sample"
    job = asyncio.run(_fetch(html="<html><body data-logged-in>ok</body></html>", url="https://evil.test/"))
    assert job.result is not None
    assert job.result.error_code is ErrorCode.INVALID_REQUEST

    sessions = SessionManager(FakeDriver())
    sessions.add(Session("s1", "a1", "sample", "/tmp/p1"))
    with pytest.raises(FetchError):
        sessions.add(Session("s2", "a2", "sample", "/tmp/p1"))


class _LoginAwarePlugin(SampleSitePlugin):
    async def login(self, ctx):  # type: ignore[no-untyped-def]
        outcome = await super().login(ctx)
        if outcome.ok:
            ctx.driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        return outcome


def _sessions(driver: FakeDriver | None = None) -> SessionManager:
    manager = SessionManager(driver or FakeDriver())
    manager.add(
        Session(
            session_id="s1",
            account_id="acct-1",
            site_id="sample",
            user_data_dir="/tmp/stealth-fetch-s1",
            credential_ref="sample/acct-1",
        )
    )
    return manager


def _service(
    *,
    html: str,
    driver: FakeDriver | None = None,
    plugin: SampleSitePlugin | None = None,
    sessions: SessionManager | None = None,
) -> tuple[FetchService, FakeDriver]:
    driver = driver or FakeDriver(html=html)
    sessions = sessions or _sessions(driver)
    plugins = PluginRegistry()
    plugins.register(plugin or SampleSitePlugin())
    creds = LocalCredentialStore()
    creds.put("sample/acct-1", Credentials(username="u", password="p"))
    service = FetchService(
        driver=driver,
        sessions=sessions,
        plugins=plugins,
        credentials=creds,
        sync_wait_s=2.0,
    )
    return service, driver


async def _fetch(
    *,
    html: str,
    driver: FakeDriver | None = None,
    sessions: SessionManager | None = None,
    url: str = "https://sample.test/home",
) -> object:
    service, _ = _service(html=html, driver=driver, sessions=sessions)
    job = await service.fetch(FetchRequest(url=url, session_id="s1"))
    await _await_done(job)
    return job


async def _await_done(job: object) -> None:
    for _ in range(100):
        if getattr(job, "state") in {JobState.DONE, JobState.FAILED, JobState.EXPIRED}:
            return
        await asyncio.sleep(0.01)
