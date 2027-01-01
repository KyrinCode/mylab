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
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BBox, Credentials, FetchRequest, FrameInfo, Session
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


def test_fetch_request_rejects_secrets() -> None:
    with pytest.raises(FetchError) as exc:
        FetchRequest.from_mapping(
            {"url": "https://sample.test/", "session_id": "s1", "password": "nope"}
        )
    assert exc.value.code == ErrorCode.INVALID_REQUEST


def test_config_rejects_headless() -> None:
    with pytest.raises(FetchError):
        config_from_mapping({"browser": {"headed": False}})
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert cfg.browser.headed is True
    assert cfg.runtime.worker_count == 1


def test_turnstile_click_point_skips_tiny_boxes() -> None:
    assert turnstile_click_point(BBox(0, 0, 10, 10)) is None
    point = turnstile_click_point(BBox(100, 50, 65, 65))
    assert point is not None
    assert point.x == 130
    assert point.y == 82.5


def test_fake_fetch_returns_html() -> None:
    html = "<html><body data-logged-in>ok</body></html>"
    result = asyncio.run(_run_fetch(html=html))
    assert result.ok is True
    assert result.html == html
    assert result.error_code is None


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


def test_sample_plugin_asks_human_for_otp() -> None:
    html = "<html><body>login</body></html>"
    broker = FakeBroker(replies=["123456"])
    result = asyncio.run(_run_fetch(html=html, broker=broker, logged_in_html=False))
    # 登录后 FakeDriver 仍返回原 HTML，is_logged_in 在 fetch 开头为 false，login 成功后继续取页。
    assert result.ok is True
    assert broker.requests
    assert broker.requests[0].kind == "otp"


async def _run_fetch(
    *,
    html: str,
    driver: FakeDriver | None = None,
    broker: FakeBroker | None = None,
    logged_in_html: bool = True,
):
    driver = driver or FakeDriver(html=html)
    store = MemorySessionStore()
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
    plugins.register(SampleSitePlugin())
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
    _ = logged_in_html
    return await orchestrator.fetch(
        FetchRequest(url="https://sample.test/home", session_id="s1", returns=["html"])
    )
