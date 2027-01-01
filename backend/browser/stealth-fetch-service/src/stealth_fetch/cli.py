"""独立 CLI：轮询 needs_input 作业，在终端提问，再把答案交回服务。

服务本身不做终端 I/O。骨架阶段用内存 FetchService；接上 HTTP 后改为走 FetchClient。
"""

from __future__ import annotations

import argparse
import asyncio

from stealth_fetch.models import Job, JobState
from stealth_fetch.orchestrator import FetchService


async def poll_and_prompt(service: FetchService, *, interval_s: float = 0.5) -> None:
    seen: set[str] = set()
    while True:
        pending = [
            job
            for job in service.jobs.values()
            if job.state is JobState.NEEDS_INPUT and job.job_id not in seen
        ]
        for job in pending:
            _prompt_job(service, job)
            seen.add(job.job_id)
        if pending and all(
            job.state in {JobState.DONE, JobState.FAILED, JobState.EXPIRED}
            for job in service.jobs.values()
        ):
            return
        await asyncio.sleep(interval_s)


def _prompt_job(service: FetchService, job: Job) -> None:
    req = job.human_input
    prompt = req.prompt if req else "input"
    if req and req.screenshot_png:
        print(f"[screenshot attached: {len(req.screenshot_png)} bytes]")
    if req and req.kind == "confirm":
        value = input(f"{prompt} [y/N]: ").strip() or "n"
    else:
        value = input(f"{prompt}: ").strip()
    service.submit_input(job.job_id, value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Submit human input for stealth-fetch jobs")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.parse_args()
    print("stealth-fetch-cli skeleton: point this at a running service in P1")
    print("service itself does no terminal I/O")


if __name__ == "__main__":
    main()
