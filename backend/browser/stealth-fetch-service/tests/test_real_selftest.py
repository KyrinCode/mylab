"""可选真浏览器回归。默认跳过。"""

from __future__ import annotations

import os

import pytest

from stealth_fetch.cli import run_selftest


@pytest.mark.real
@pytest.mark.skipif(os.environ.get("STEALTH_FETCH_REAL") != "1", reason="set STEALTH_FETCH_REAL=1")
def test_real_selftest() -> None:
    import asyncio

    code = asyncio.run(run_selftest("config.example.yaml"))
    assert code == 0
