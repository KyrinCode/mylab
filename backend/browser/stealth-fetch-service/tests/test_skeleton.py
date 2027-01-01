"""FastAPI + FakeDriver 合同测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sites.sample_site import SampleSitePlugin
from stealth_fetch.api import create_app
from stealth_fetch.cloudflare import CloudflareChallenge, turnstile_click_point
from stealth_fetch.config import load_config
from stealth_fetch.credentials import LocalCredentialStore
from stealth_fetch.driver import FakeDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BBox, Credentials, FetchRequest, FrameInfo, LaunchSpec
from stealth_fetch.orchestrator import FetchService
from stealth_fetch.plugins import PluginRegistry
from stealth_fetch.session import SessionManager

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEALTH_FETCH_TOKEN", TOKEN)


def test_config_yaml() -> None:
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
    with _client(tmp_path, html="<html><body data-logged-in>ok</body></html>") as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.status_code == 200
        body = resp.json()
        assert body["state"] == "succeeded"
        assert body["result"]["login_state"] == "logged_in"


def test_unknown_login_is_fail_closed(tmp_path: Path) -> None:
    with _client(tmp_path, html="<html><body>no markers</body></html>") as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.status_code == 202
        assert resp.json()["state"] == "needs_input"
        assert resp.json()["input"]["input_request_id"]


def test_challenge_click_then_redetect(tmp_path: Path) -> None:
    driver = FakeDriver(
        html="<html><body data-logged-in>challenge</body></html>",
        frames=[FrameInfo(url="https://challenges.cloudflare.com/x", bbox=BBox(10, 20, 65, 40))],
        headers={"cf-mitigated": "challenge"},
    )
    with _client(tmp_path, driver=driver) as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.status_code == 200
        assert driver.clicks and driver.clicks[0].x == 40


def test_challenge_not_cleared_fails(tmp_path: Path) -> None:
    driver = FakeDriver(
        html="<html><body>_cf_chl_opt</body></html>",
        frames=[FrameInfo(url="https://challenges.cloudflare.com/x", bbox=BBox(10, 20, 65, 40))],
        challenge_clears_on_click=False,
    )
    with _client(tmp_path, driver=driver) as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.status_code == 200
        assert resp.json()["result"]["error_code"] == ErrorCode.CHALLENGE_FAILED.value
        assert driver.reloads == 1


def test_hard_block_cools_down(tmp_path: Path) -> None:
    driver = FakeDriver(html="<html>error 1020</html>", status=403, headers={"cf-mitigated": "block"})
    service, sessions = _service(tmp_path, driver=driver)
    with TestClient(create_app(service)) as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.json()["result"]["error_code"] == ErrorCode.BLOCKED.value
        assert sessions.get("s1", check_cooldown=False).state.value == "cooldown"


def test_needs_input_and_input_conflict(tmp_path: Path) -> None:
    service, _ = _service(tmp_path, html="<html><body data-login-form>login</body></html>")
    with TestClient(create_app(service)) as client:
        resp = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert resp.status_code == 202
        job = resp.json()
        assert job["state"] == "needs_input"
        bad = client.post(
            f"/v1/jobs/{job['job_id']}/input",
            json={"input_request_id": "wrong", "value": "123456"},
            headers=AUTH,
        )
        assert bad.status_code == 409
        service.driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        ok = client.post(
            f"/v1/jobs/{job['job_id']}/input",
            json={"input_request_id": job["input"]["input_request_id"], "value": "123456"},
            headers=AUTH,
        )
        assert ok.status_code == 200
        done = client.get(f"/v1/jobs/{job['job_id']}", headers=AUTH)
        assert done.json()["state"] == "succeeded"


def test_second_job_queues_instead_of_session_locked(tmp_path: Path) -> None:
    service, _ = _service(tmp_path, html="<html><body data-login-form>login</body></html>")
    service.sync_wait_s = 0.2
    with TestClient(create_app(service)) as client:
        first = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"}, headers=AUTH)
        assert first.json()["state"] == "needs_input"
        second = client.post("/v1/fetch", json={"url": "https://sample.test/other", "session_id": "s1"}, headers=AUTH)
        assert second.status_code == 202
        assert second.json()["state"] == "queued"


def test_auth_and_domain_mismatch(tmp_path: Path) -> None:
    with _client(tmp_path, html="<html><body data-logged-in>ok</body></html>") as client:
        denied = client.post("/v1/fetch", json={"url": "https://sample.test/home", "session_id": "s1"})
        assert denied.status_code == 401
        bad = client.post("/v1/fetch", json={"url": "https://evil.test/", "session_id": "s1"}, headers=AUTH)
        assert bad.status_code == 400


def test_sessions_and_profile_rules(tmp_path: Path) -> None:
    with _client(tmp_path, html="<html><body data-logged-in>ok</body></html>") as client:
        listed = client.get("/v1/sessions", headers=AUTH)
        assert listed.status_code == 200
        assert listed.json()["sessions"][0]["session_id"] == "s1"
    sessions = SessionManager(FakeDriver(), profile_root=tmp_path / "profiles2", state_path=tmp_path / "s.sqlite")
    sessions.register("s1", "sample")
    assert (tmp_path / "profiles2" / "s1").is_dir()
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
        handle = await driver.launch(LaunchSpec("/tmp/x"))
        page = await driver.new_page(handle)
        nav = await driver.goto(page, "https://sample.test/", 5)
        detected = await CloudflareChallenge().detect(driver, page, nav)
        assert detected is not None

    asyncio.run(_run())


def _client(tmp_path: Path, *, html: str = "", driver: FakeDriver | None = None) -> TestClient:
    service, _ = _service(tmp_path, html=html, driver=driver)
    return TestClient(create_app(service))


def _service(
    tmp_path: Path, *, html: str = "", driver: FakeDriver | None = None
) -> tuple[FetchService, SessionManager]:
    driver = driver or FakeDriver(html=html or "<html><body data-logged-in>ok</body></html>")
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
