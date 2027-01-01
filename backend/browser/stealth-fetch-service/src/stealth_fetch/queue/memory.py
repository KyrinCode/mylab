"""进程内作业队列。第一期配合单 worker；接口按以后换后端保留。"""

from __future__ import annotations

import asyncio

from stealth_fetch.models import FetchResult, Job, JobState


class MemoryTaskQueue:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[Job] = asyncio.Queue()
        self.jobs: dict[str, Job] = {}

    async def enqueue(self, job: Job) -> str:
        self.jobs[job.job_id] = job
        await self._queue.put(job)
        return job.job_id

    async def dequeue(self) -> Job:
        return await self._queue.get()

    async def complete(self, job_id: str, result: FetchResult) -> None:
        job = self.jobs[job_id]
        job.result = result
        job.state = JobState.DONE if result.ok else JobState.FAILED
        self._queue.task_done()

    def get(self, job_id: str) -> Job:
        return self.jobs[job_id]
