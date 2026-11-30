"""内存异步任务队列、取消控制与 SSE 进度广播中心。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable

from inkvoice import db

logger = logging.getLogger("inkvoice.jobs")

JobCoroutineFactory = Callable[
    [Callable[[int, int, str], Awaitable[None]], asyncio.Event],
    Awaitable[Any],
]


class JobManager:
    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancels: dict[str, asyncio.Event] = {}
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    def _broadcast(self, job_id: str, payload: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(job_id, ())):
            q.put_nowait(payload)

    def start_job(
        self,
        project_id: str,
        job_type: str,
        factory: JobCoroutineFactory,
        *,
        total: int = 0,
        message: str = "任务已启动...",
    ) -> dict[str, Any]:
        job = db.create_job(project_id, job_type, total=total, message=message)
        job_id = job["id"]
        logger.info("启动任务 %s (%s): %s", job_id, job_type, message)
        cancel_event = asyncio.Event()
        self._cancels[job_id] = cancel_event

        async def progress_cb(progress: int, cur_total: int, msg: str) -> None:
            logger.info("[%s] %s/%s - %s", job_id, progress, cur_total, msg)
            updated = db.update_job(job_id, progress=progress, total=cur_total, message=msg)
            if updated:
                self._broadcast(job_id, updated)

        async def runner() -> None:
            try:
                result = await factory(progress_cb, cancel_event)
                if cancel_event.is_set():
                    logger.warning("任务已取消: %s", job_id)
                    updated = db.update_job(job_id, status="cancelled", message="任务已手动取消")
                else:
                    cur = db.get_job(job_id) or job
                    final_total = cur["total"] if cur["total"] > 0 else 1
                    logger.info("任务完成: %s (%s)", job_id, cur.get("message") or "OK")
                    updated = db.update_job(
                        job_id,
                        status="completed",
                        progress=final_total,
                        total=final_total,
                        message=cur.get("message") or "任务完成",
                    )
                if updated:
                    self._broadcast(job_id, {**updated, "result": result})
            except asyncio.CancelledError:
                logger.warning("任务被中断: %s", job_id)
                updated = db.update_job(job_id, status="cancelled", message="任务已取消")
                if updated:
                    self._broadcast(job_id, updated)
            except Exception as exc:
                logger.exception("任务执行失败 %s: %s", job_id, exc)
                updated = db.update_job(
                    job_id,
                    status="failed",
                    error=str(exc),
                    message=f"任务失败: {str(exc)[:180]}",
                )
                if updated:
                    self._broadcast(job_id, updated)
            finally:
                self._tasks.pop(job_id, None)
                self._cancels.pop(job_id, None)

        task = asyncio.create_task(runner())
        self._tasks[job_id] = task
        return job

    def is_active(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        return bool(task and not task.done())

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        ev = self._cancels.get(job_id)
        if ev:
            ev.set()
        task = self._tasks.get(job_id)
        if task and not task.done():
            db.update_job(job_id, message="正在取消任务...")
            task.cancel()
        return db.get_job(job_id)

    async def subscribe(self, job_id: str):
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[job_id].add(q)
        try:
            initial = db.get_job(job_id)
            if initial:
                yield f"data: {json.dumps(initial, ensure_ascii=False)}\n\n"
                if initial["status"] in ("completed", "failed", "cancelled"):
                    return
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    if payload.get("status") in ("completed", "failed", "cancelled"):
                        return
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers[job_id].discard(q)


job_manager = JobManager()
