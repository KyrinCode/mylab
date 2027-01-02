"""stealth-fetch-cli：login / input / selftest。服务本身不做终端 I/O。"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

from stealth_fetch.client import FetchClient
from stealth_fetch.cloudflare import CloudflareChallenge
from stealth_fetch.config import load_config
from stealth_fetch.driver import PatchrightDriver
from stealth_fetch.models import LaunchSpec
from stealth_fetch.plugins import load_plugins
from stealth_fetch.session import ProfileLock, SessionManager

SELFTEST_TARGETS = (
    (
        "https://www.scrapingcourse.com/cloudflare-challenge",
        "scrapingcourse",
    ),
    (
        "https://nopecha.com/demo/cloudflare",
        "nopecha",
    ),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="stealth-fetch CLI")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--config", default="config.example.yaml")
    sub = parser.add_subparsers(dest="command", required=True)
    login = sub.add_parser("login", help="headed manual login for one profile")
    login.add_argument("session_id")
    sub.add_parser("input", help="poll needs_input jobs and submit answers")
    sub.add_parser("selftest", help="run Cloudflare demo targets")
    args = parser.parse_args()
    if args.command == "login":
        asyncio.run(_login(args.session_id, args.config))
    elif args.command == "input":
        _input_loop(args.base_url)
    elif args.command == "selftest":
        raise SystemExit(asyncio.run(_selftest(args.config)))


async def _login(session_id: str, config_path: str) -> None:
    cfg = load_config(config_path if Path(config_path).is_file() else None)
    driver = PatchrightDriver()
    manager = SessionManager(
        driver,
        profile_root=cfg.profile_root,
        state_path=cfg.state_path,
        headed=True,
        channel=cfg.channel,
        executable_path=cfg.executable_path,
    )
    session = manager.get(session_id, check_cooldown=False)
    lock = ProfileLock(Path(session.user_data_dir))
    try:
        lock.acquire()
    except Exception as exc:
        raise SystemExit(f"cannot lock profile; stop the service first: {exc}") from exc
    plugins = load_plugins(cfg.sites_dir, cfg.extra_sites_dirs)
    login_url = "about:blank"
    try:
        plugin = plugins.get(session.site_id)
        login_url = getattr(plugin, "login_url", None) or "about:blank"
    except Exception:
        login_url = "about:blank"
    handle = await driver.launch(
        LaunchSpec(
            user_data_dir=session.user_data_dir,
            headed=True,
            channel=cfg.channel,
            executable_path=cfg.executable_path,
            chromium_sandbox=cfg.chromium_sandbox,
        )
    )
    page = await driver.new_page(handle)
    try:
        await driver.goto(page, login_url, 60.0)
        print(f"login window open for {session_id}: {login_url}")
        input("登录完成后按 Enter 关闭浏览器...")
    finally:
        await driver.close_page(page)
        await driver.close(handle)
        lock.release()


def _input_loop(base_url: str) -> None:
    client = FetchClient(base_url)
    print("polling needs_input jobs; Ctrl+C to stop")
    while True:
        for job in client.list_needs_input():
            prompt = (job.get("input") or {}).get("prompt", "input")
            request_id = (job.get("input") or {}).get("input_request_id", "")
            value = input(f"{job['job_id']} {prompt}: ").strip()
            client.submit_input(job["job_id"], request_id, value)
        time.sleep(0.5)


async def run_selftest(config_path: str | None = None) -> int:
    cfg = load_config(config_path if config_path and Path(config_path).is_file() else None)
    driver = PatchrightDriver()
    challenge = CloudflareChallenge()
    profile = tempfile.mkdtemp(prefix="stealth-selftest-")
    handle = await driver.launch(
        LaunchSpec(
            user_data_dir=profile,
            headed=True,
            channel=cfg.channel or "chrome",
            executable_path=cfg.executable_path,
            chromium_sandbox=cfg.chromium_sandbox,
        )
    )
    failed = False
    try:
        for url, kind in SELFTEST_TARGETS:
            page = await driver.new_page(handle)
            attempts = 1
            challenge_seen = False
            outcome = "none"
            detail = ""
            try:
                nav = await driver.goto(page, url, 60.0)
                detection = await challenge.detect(driver, page, nav)
                if detection is not None:
                    challenge_seen = True
                    result = await challenge.resolve(driver, page, detection, nav)
                    outcome = result.value
                    if result.value != "passed":
                        attempts = 2
                        await driver.reload(page, 30.0)
                        detection = await challenge.detect(driver, page, nav)
                        if detection is None:
                            outcome = "passed"
                        else:
                            result = await challenge.resolve(driver, page, detection, nav)
                            outcome = result.value
                html = await driver.content(page)
                still = await challenge.detect(driver, page, None)
                passed = _selftest_passed(kind, html, still)
                if not passed and outcome == "none":
                    outcome = "failed"
            except Exception as exc:
                passed = False
                outcome = "failed"
                detail = str(exc)
            line = (
                f"{kind}: {'PASS' if passed else 'FAIL'} "
                f"attempts={attempts} challenge_seen={challenge_seen} outcome={outcome}"
            )
            if detail:
                line += f" detail={detail}"
            print(line)
            failed = failed or not passed
            await driver.close_page(page)
    finally:
        await driver.close(handle)
    return 1 if failed else 0


async def _selftest(config_path: str) -> int:
    return await run_selftest(config_path)


def _selftest_passed(kind: str, html: str, detection: object) -> bool:
    if kind == "scrapingcourse":
        return "You bypassed the Cloudflare challenge" in html
    title_ok = "NopeCHA - CAPTCHA Demo" in html
    return title_ok and detection is None


if __name__ == "__main__":
    main()
    sys.exit(0)
