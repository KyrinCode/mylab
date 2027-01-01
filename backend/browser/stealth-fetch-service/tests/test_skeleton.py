"""骨架冒烟测试：导入、模型、假驱动编排、挑战点击点、插件与 Broker。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from plugins.sample_site import SampleSitePlugin
from stealth_fetch.api.app import create_app
from stealth_fetch.broker.fake import FakeBroker
from stealth_fetch.broker.terminal import TerminalBroker
from stealth_fetch.challenge.cloudflare import CloudflareChallengeHandler, turnstile_click_point
from stealth_fetch.config import config_from_mapping, load_config
from stealth_fetch.credentials.memory import MemoryCredentialStore
from stealth_fetch.driver.fake import FakeDriver
from stealth_fetch.driver.patchright_driver import PatchrightDriver
from stealth_fetch.errors import ErrorCode, ErrorLayer, FetchError, error_layer, http_status_for
from stealth_fetch.models import BBox, Credentials, FetchRequest, FrameInfo, Job, JobState, Session
from stealth_fetch.orchestrator import FetchOrchestrator
from stealth_fetch.plugin.registry import PluginRegistry
from stealth_fetch.session.manager import SessionManager
from stealth_fetch.session.store import MemorySessionStore


def test_package_imports() -> None:
    import stealth_fetch

    assert stealth_fetch.__version__ == "0.1.0"
    assert TerminalBroker is not None
    assert PatchrightDriver.name == "patchright"
    app = create_app()
    assert app is not None
    assert JobState.NEEDS_INPUT.value == "needs_input"


def test_fetch_request_rejects_secrets_and_cookies() -> None:
    with pytest.raises(FetchError) as exc:
        FetchRequest.from_mapping(
            {"url": "https://sample.test/", "session_id": "s1", "password": "nope"}
        )
    assert exc.value.code == ErrorCode.INVALID_REQUEST
    with pytest.raises(FetchError):
        FetchRequest.from_mapping(
            {"url": "https://sample.test/", "session_id": "s1", "returns": ["html", "cookies"]}
        )


def test_config_defaults_to_local_visible_chrome() -> None:
    with pytest.raises(FetchError):
        config_from_mapping({"browser": {"headed": False}})
    with pytest.raises(FetchError):
        config_from_mapping({"runtime": {"hide_window": True}})
    with pytest.raises(FetchError):
        config_from_mapping({"runtime": {"mode": "linux_xvfb"}})
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert cfg.browser.headed is True
    assert cfg.runtime.worker_count == 1
    assert cfg.runtime.mode == "local"
    assert cfg.debug.return_cookies is False
    docker = config_from_mapping({"runtime": {"mode": "docker"}})
    assert docker.runtime.mode == "docker"


def test_error_layers() -> None:
    assert error_layer(ErrorCode.SESSION_LOCKED) is ErrorLayer.SERVICE
    assert http_status_for(ErrorCode.SESSION_LOCKED) == 409
    assert http_status_for(ErrorCode.INVALID_REQUEST) == 400
    assert http_status_for(ErrorCode.OVERLOADED) == 503
    assert error_layer(ErrorCode.BLOCKED) is ErrorLayer.TARGET
    assert http_status_for(ErrorCode.BLOCKED) == 200
    job = Job(
        job_id="j1",
        request=FetchRequest(url="https://sample.test/", session_id="s1"),
        trace_id="t1",
    )
    assert job.state is JobState.RUNNING


def test_turnstile_click_point_skips_tiny_boxes() -> None:
    assert turnstile_click_point(BBox(0, 0, 10, 10)) is None
    point = turnstile_click_point(BBox(100, 50, 65, 65))
    assert point is not None
    assert point.x == 130
    assert point.y == 82.5


def test_fake_fetch_returns_html_without_cookies() -> None:
    html = "<html><body data-logged-in>ok</body></html>"
    result = asyncio.run(_run_fetch(html=html))
    assert result.ok is True
    assert result.html == html
    assert result.cookies is None
    assert result.error_code is None
    assert result.job_id


def test_cloudflare_handler_clicks_via_fake_driver() -> None:
    html = "<html><body data-logged-in>cleared</body></html>"
    frames = [
        FrameInfo(
            url="https://challenges.cloudflare.com/cdn-cgi/challenge",
            bbox=BBox(10, 20, 65, 40),
        )
    ]
    driver = FakeDriver(html=html, frames=frames)
    result = asyncio.run(_run_fetch(html=html, driver=driver))
    assert result.ok is True
    assert result.challenge_vendor == "cloudflare"
    assert len(driver.clicks) == 1
    assert driver.clicks[0].x == 40
    assert driver.clicks[0].y == 40


def test_hard_block_does_not_retry_and_cools_down() -> None:
    html = "<html><body>Sorry, you have been blocked. Error 1020</body></html>"
    store = MemorySessionStore()
    result = asyncio.run(_run_fetch(html=html, store=store))
    assert result.ok is False
    assert result.error_code == ErrorCode.BLOCKED
    assert result.retryable is False
    session = asyncio.run(store.get("s1"))
    assert session.state.value == "cooldown"


def test_sample_plugin_asks_human_for_otp() -> None:
    html = "<html><body data-login-form>login</body></html>"
    broker = FakeBroker(replies=["123456"])
    plugin = _LoginAwarePlugin()
    result = asyncio.run(_run_fetch(html=html, broker=broker, plugin=plugin))
    assert result.ok is True
    assert broker.requests
    assert broker.requests[0].kind == "otp"
    assert result.html is not None
    assert "data-logged-in" in result.html


class _LoginAwarePlugin(SampleSitePlugin):
    async def login(self, ctx):  # type: ignore[no-untyped-def]
        outcome = await super().login(ctx)
        if outcome.ok:
            driver = ctx.driver
            driver.html = "<html><body data-logged-in>ok</body></html>"  # type: ignore[attr-defined]
        return outcome


async def _run_fetch(
    *,
    html: str,
    driver: FakeDriver | None = None,
    broker: FakeBroker | None = None,
    plugin: SampleSitePlugin | None = None,
    store: MemorySessionStore | None = None,
):
    driver = driver or FakeDriver(html=html)
    store = store or MemorySessionStore()
    await store.put(
        Session(
            session_id="s1",
            account_id="acct-1",
            site_id="sample",
            user_data_dir="/tmp/stealth-fetch-s1",
            credential_ref="vault/sample/acct-1",
        )
    )
    plugins = PluginRegistry()
    plugins.register(plugin or SampleSitePlugin())
    orchestrator = FetchOrchestrator(
        driver=driver,
        sessions=SessionManager(store),
        plugins=plugins,
        broker=broker or FakeBroker(),
        credentials=MemoryCredentialStore(
            {"vault/sample/acct-1": Credentials(username="u", password="p")}
        ),
        challenges=[CloudflareChallengeHandler()],
    )
    return await orchestrator.fetch(
        FetchRequest(url="https://sample.test/home", session_id="s1", returns=["html"])
    )
