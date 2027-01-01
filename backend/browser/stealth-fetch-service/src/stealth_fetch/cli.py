"""stealth-fetch-cli：login / input / selftest。服务本身不做终端 I/O。"""

from __future__ import annotations

import argparse
import os
import time

from stealth_fetch.client import FetchClient
from stealth_fetch.config import load_config
from stealth_fetch.session import ProfileLock, SessionManager
from stealth_fetch.driver import FakeDriver

SELFTEST_TARGETS = (
    "https://www.scrapingcourse.com/cloudflare-challenge",
    "https://nopecha.com/demo/cloudflare",
)


def main() -> None:
    parser = argparse.ArgumentParser(description="stealth-fetch CLI")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    sub = parser.add_subparsers(dest="command", required=True)
    login = sub.add_parser("login", help="headed manual login for one profile")
    login.add_argument("session_id")
    sub.add_parser("input", help="poll needs_input jobs and submit answers")
    sub.add_parser("selftest", help="run Cloudflare demo targets")
    args = parser.parse_args()
    if args.command == "login":
        _login(args.session_id)
    elif args.command == "input":
        _input_loop(args.base_url)
    elif args.command == "selftest":
        _selftest(args.base_url)


def _login(session_id: str) -> None:
    cfg = load_config("config.example.yaml")
    manager = SessionManager(
        FakeDriver(),
        profile_root=cfg.profile_root,
        state_path=cfg.state_path,
    )
    session = manager.get(session_id, check_cooldown=False)
    lock = ProfileLock(os.path.abspath(session.user_data_dir))
    try:
        lock.acquire()
    except Exception as exc:
        raise SystemExit(f"cannot lock profile; stop the service first: {exc}") from exc
    print(f"profile ready for manual login: {session.user_data_dir}")
    print("P1: launch headed Patchright persistent context here, then close it.")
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


def _selftest(base_url: str) -> None:
    client = FetchClient(base_url)
    print("selftest requires a registered session and a running Patchright service")
    for url in SELFTEST_TARGETS:
        print(f"target {url}: not executed in skeleton")
    _ = client


if __name__ == "__main__":
    main()
