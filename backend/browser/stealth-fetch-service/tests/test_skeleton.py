"""新合同下的骨架测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from sites.sample_site import SampleSitePlugin
from stealth_fetch.cloudflare import CloudflareChallenge, turnstile_click_point
from stealth_fetch.config import load_config
from stealth_fetch.credentials import LocalCredentialStore
from stealth_fetch.driver import FakeDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BBox, Credentials, FetchRequest, FrameInfo, JobState, LoginState
from stealth_fetch.orchestrator import FetchService
from stealth_fetch.plugins import PluginRegistry
from stealth_fetch.session import SessionManager


def test_config_yaml(tmp_path: Path) -> None:
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert cfg.host == "127.0.0.1"
    assert cfg.recycle_after_fetches is None
    assert cfg.queue_size == 32


def test_request_rejects_secrets() -> None:
    with pytest.raises(FetchError):
        FetchRequest.from_mapping({"url": "https://sample.test/", "session_id": "s1", "password": "x"})


def test_turnstile_click_point() -> None:
    assert turnstile_click_point(BBox(0, 0, 10, 10)) is None
    point = turnstile_click_point(BBox(100, 50, 65, 65))
    assert point is not None and point.x == 130


def test_fetch_html(tmp_path: Path) -> None:
    job = asyncio.run(_fetch(tmp_path, html="<html><body data-logged-in>ok</body></html>"))
    assert job.state is JobState.SUCCEEDED
    assert job.result is not None and job.result.login_state == LoginState.LOGGED_IN.value


def test_unknown_login_is_fail_closed(tmp_path: Path) -> None:
    async def _run() -> None:
        service, _ = _service(tmp_path, html="<html><body>no markers</body></html>")
        job = await service.fetch(FetchRequest(url="https://sample.test/home", session_id="s1"))
        assert job.state is JobState.NEEDS_INPUT
        await service.stop()

    asyncio.run(_run())


def test_challenge_click_then_redetect(tmp_path: Path) -> None:
    driver = FakeDriver(
        html="<html><body data-logged-in>challenge</body></html>",
        frames=[FrameInfo(url="https://challenges.cloudflare.com/x", bbox=BBox(10, 20, 65, 40))],
        headers={"cf-mitigated": "challenge"},
    )
    job = asyncio.run(_fetch(tmp_path, driver=driver))
    assert job.state is JobState.SUCCEEDED
    assert driver.clicks and driver.clicks[0].x == 40


def test_challenge_not_cleared_fails(tmp_path: Path) -> None:
    driver = FakeDriver(
        html="<html><body>_cf_chl_opt</body></html>",
        frames=[FrameInfo(url="https://challenges.cloudflare.com/x", bbox=BBox(10, 20, 65, 40))],
        challenge_clears_on_click=False,
    )
    job = asyncio.run(_fetch(tmp_path, driver=driver, login=False))
    assert job.result is not None
    assert job.result.error_code is ErrorCode.CHALLENGE_FAILED
    assert driver.reloads == 1


def test_hard_block_cools_down(tmp_path: Path) -> None:
    driver = FakeDriver(html="<html>error 1020</html>", status=403, headers={"cf-mitigated": "block"})
    service, sessions = _service(tmp_path, html=driver.html, driver=driver)
    job = asyncio.run(_run_fetch(service, "https://sample.test/home"))
    assert job.result is not None and job.result.error_code is ErrorCode.BLOCKED
    assert sessions.get("s1", check_cooldown=False).state.value == "cooldown"


def test_needs_input_returns_immediately(tmp_path: Path) -> None:
    async def _run() -> None:
        service, _ = _service(tmp_path, html="<html><body data-login-form>login</body></html>")
        job = await service.fetch(FetchRequest(url="https://sample.test/home", session_id="s1"))
        assert job.state is JobState.NEEDS_INPUT
        assert job.human_input is not None
        with pytest.raises(FetchError) as exc:
            service.submit_input(job.job_id, "wrong", "123456")
        assert exc.value.code is ErrorCode.INPUT_CONFLICT
        service.driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        service.submit_input(job.job_id, job.human_input.input_request_id, "123456")
        await _await_done(job)
        assert job.state is JobState.SUCCEEDED
        await service.stop()

    asyncio.run(_run())


def test_second_job_queues_instead_of_session_locked(tmp_path: Path) -> None:
    async def _run() -> None:
        service, _ = _service(tmp_path, html="<html><body data-login-form>login</body></html>")
        first = await service.fetch(FetchRequest(url="https://sample.test/home", session_id="s1"))
        assert first.state is JobState.NEEDS_INPUT
        second = await service.fetch(FetchRequest(url="https://sample.test/other", session_id="s1"))
        assert second.state is JobState.QUEUED
        assert first.human_input is not None
        service.driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        service.submit_input(first.job_id, first.human_input.input_request_id, "123456")
        await _await_done(first)
        await service.stop()

    asyncio.run(_run())


def test_domain_mismatch_and_profile_rules(tmp_path: Path) -> None:
    async def _bad() -> None:
        service, _ = _service(tmp_path, html="<html><body data-logged-in>ok</body></html>")
        with pytest.raises(FetchError) as exc:
            await service.fetch(FetchRequest(url="https://evil.test/", session_id="s1"))
        assert exc.value.code is ErrorCode.INVALID_REQUEST
        await service.stop()

    asyncio.run(_bad())
    sessions = SessionManager(FakeDriver(), profile_root=tmp_path / "profiles", state_path=tmp_path / "s.sqlite")
    sessions.register("s1", "sample")
    assert (tmp_path / "profiles" / "s1").is_dir()
    with pytest.raises(FetchError):
        from stealth_fetch.session import _assert_safe_profile

        _assert_safe_profile(Path.home() / "Library/Application Support/Google/Chrome", tmp_path)


def test_cf_clearance_is_not_success() -> None:
    driver = FakeDriver(
        html="<html>_cf_chl_opt</html>",
        headers={"cf-mitigated": "challenge"},
        frames=[FrameInfo(url="https://challenges.cloudflare.com/x", bbox=BBox(0, 0, 80, 40))],
        challenge_clears_on_click=False,
    )
    driver._cookie_jar = [{"name": "cf_clearance", "value": "x"}]

    async def _run() -> None:
        handle = await driver.launch(__import__("stealth_fetch.models", fromlist=["LaunchSpec"]).LaunchSpec("/tmp/x"))
        page = await driver.new_page(handle)
        nav = await driver.goto(page, "https://sample.test/", 5)
        detected = await CloudflareChallenge().detect(driver, page, nav)
        assert detected is not None

    asyncio.run(_run())


async def _fetch(
    tmp_path: Path,
    *,
    html: str = "<html><body data-logged-in>ok</body></html>",
    driver: FakeDriver | None = None,
    url: str = "https://sample.test/home",
    login: bool = True,
) -> object:
    service, _ = _service(tmp_path, html=html, driver=driver)
    job = await service.fetch(FetchRequest(url=url, session_id="s1"))
    if login and job.state is JobState.NEEDS_INPUT and job.human_input is not None:
        service.driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        service.submit_input(job.job_id, job.human_input.input_request_id, "123456")
    await _await_done(job)
    await service.stop()
    return job


async def _run_fetch(service: FetchService, url: str) -> object:
    job = await service.fetch(FetchRequest(url=url, session_id="s1"))
    await _await_done(job)
    await service.stop()
    return job


def _service(
    tmp_path: Path, *, html: str, driver: FakeDriver | None = None
) -> tuple[FetchService, SessionManager]:
    driver = driver or FakeDriver(html=html)
    sessions = SessionManager(driver, profile_root=tmp_path / "profiles", state_path=tmp_path / "state.sqlite")
    sessions.register("s1", "sample")
    plugins = PluginRegistry()
    plugins.register(SampleSitePlugin())
    creds = LocalCredentialStore()
    creds.put("sample/s1", Credentials(username="u", password="p"))
    service = FetchService(
        driver=driver,
        sessions=sessions,
        plugins=plugins,
        credentials=creds,
        sync_wait_s=2.0,
        fetch_timeout_s=5.0,
    )
    return service, sessions


async def _await_done(job: object) -> None:
    for _ in range(200):
        if getattr(job, "state") in {JobState.SUCCEEDED, JobState.FAILED}:
            return
        await asyncio.sleep(0.01)
