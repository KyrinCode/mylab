"""单 worker 草图。第一期全局串行取出作业。"""

from __future__ import annotations

from stealth_fetch.models import JobState
from stealth_fetch.orchestrator import FetchOrchestrator
from stealth_fetch.protocols import JobQueue


class SerialWorker:
    def __init__(self, queue: JobQueue, orchestrator: FetchOrchestrator) -> None:
        self.queue = queue
        self.orchestrator = orchestrator

    async def run_once(self) -> None:
        job = await self.queue.dequeue()
        job.state = JobState.RUNNING
        result = await self.orchestrator.fetch(job.request)
        result.job_id = job.job_id
        result.trace_id = job.trace_id
        await self.queue.complete(job.job_id, result)

    async def run_forever(self) -> None:
        # TODO: 服务进程里循环；收到取消信号后停在作业边界。
        while True:
            await self.run_once()
