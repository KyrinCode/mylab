"""单 worker 草图。第一期全局串行取出任务。"""

from __future__ import annotations

from stealth_fetch.orchestrator import FetchOrchestrator
from stealth_fetch.protocols import TaskQueue


class SerialWorker:
    def __init__(self, queue: TaskQueue, orchestrator: FetchOrchestrator) -> None:
        self.queue = queue
        self.orchestrator = orchestrator

    async def run_once(self) -> None:
        task = await self.queue.dequeue()
        result = await self.orchestrator.fetch(task.request)
        result.task_id = task.task_id
        result.trace_id = task.trace_id
        await self.queue.complete(task.task_id, result)

    async def run_forever(self) -> None:
        # TODO: 服务进程里循环；收到取消信号后停在任务边界。
        while True:
            await self.run_once()
