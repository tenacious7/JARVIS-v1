"""Single-active-task manager tailored for 6 GB RAM / 4 GB VRAM hardware.

Prevents overlapping LLM inference sessions from exhausting limited memory
and records task execution timings.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass


@dataclass
class TaskRecord:
    task_id: str
    kind: str
    started_at: float
    finished_at: float | None = None
    status: str = "running"

    @property
    def duration_ms(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.perf_counter()
        return round((end - self.started_at) * 1000.0, 2)


class TaskManager:
    """Serializes active LLM tasks so only one inference runs at a time."""

    def __init__(self, single_active_session: bool = True) -> None:
        self._single_active_session = single_active_session
        self._lock = threading.Lock()
        self._active_task: TaskRecord | None = None
        self._history: list[TaskRecord] = []

    @property
    def active_task(self) -> TaskRecord | None:
        return self._active_task

    def begin_task(self, kind: str) -> TaskRecord:
        if self._single_active_session:
            acquired = self._lock.acquire(blocking=False)
            if not acquired:
                raise RuntimeError(
                    "Another Jarvis inference task is already running. "
                    "Single-session guard is enabled to protect system RAM/VRAM."
                )
        record = TaskRecord(
            task_id=uuid.uuid4().hex[:8],
            kind=kind,
            started_at=time.perf_counter(),
        )
        self._active_task = record
        return record

    def finish_task(self, record: TaskRecord, status: str = "completed") -> None:
        record.finished_at = time.perf_counter()
        record.status = status
        self._history.append(record)
        if len(self._history) > 50:
            self._history.pop(0)
        self._active_task = None
        if self._single_active_session and self._lock.locked():
            self._lock.release()
