"""进程内队列。第一期配合单 worker；接口按以后换后端保留。"""

from __future__ import annotations

import asyncio

from stealth_fetch.models import FetchResult, FetchTask


class MemoryTaskQueue:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[FetchTask] = asyncio.Queue()
        self.results: dict[str, FetchResult] = {}

    async def enqueue(self, task: FetchTask) -> str:
        await self._queue.put(task)
        return task.task_id

    async def dequeue(self) -> FetchTask:
        return await self._queue.get()

    async def complete(self, task_id: str, result: FetchResult) -> None:
        self.results[task_id] = result
        self._queue.task_done()
