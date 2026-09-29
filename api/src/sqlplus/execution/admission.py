"""Per-user slots and per-target FIFO in front of the S2c2 registry."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic

from sqlplus.asyncutil import shield_cleanup
from sqlplus.execution.budget import EffectiveBudget
from sqlplus.secrets import SecretsUnavailable
from sqlplus.targets import (
    TargetConnectionFailed,
    TargetInactive,
    TargetQueueTimeout,
    TargetTimeout,
)

_ERRORS = {
    "invalid_parameter": (400, False, "run.invalid_parameter"),
    "denied": (403, False, "run.denied"),
    "sql_rejected": (422, False, "run.sql_rejected"),
    "queue_timeout": (503, True, "run.queue_timeout"),
    "timeout": (504, True, "run.timeout"),
    "connection": (503, True, "run.connection_unavailable"),
    "driver": (502, False, "run.driver_error"),
    "schema_drift": (409, False, "run.schema_drift"),
    "draft_conflict": (409, False, "run.draft_conflict"),
    "byte_cap": (422, False, "run.byte_cap_too_small"),
    "cancelled": (499, False, "run.cancelled"),
    "deadline_reaper": (504, True, "run.deadline_reaper"),
}


class StreamError(RuntimeError):
    def __init__(self, error_class: str, message_key: str | None = None) -> None:
        error_class = error_class if error_class in _ERRORS else "driver"
        status, retryable, default_key = _ERRORS[error_class]
        super().__init__(message_key or default_key)
        self.error_class = error_class
        self.message_key = message_key or default_key
        self.retryable = retryable
        self.http_status = status

    def as_dict(self) -> dict[str, object]:
        return {
            "error_class": self.error_class,
            "message_key": self.message_key,
            "retryable": self.retryable,
        }


@dataclass(eq=False)
class _Waiter:
    task: asyncio.Task[object] | None
    user_id: int
    connection_id: int
    user_owned: bool = False
    connection_owned: bool = False
    cancelled: bool = False
    acquiring: bool = False


class AdmissionQueue:
    def __init__(self) -> None:
        self._condition = asyncio.Condition()
        self._users: dict[int, int] = defaultdict(int)
        self._connections: dict[int, int] = defaultdict(int)
        self._queues: dict[int, deque[_Waiter]] = defaultdict(deque)
        self._waiters: dict[asyncio.Task[object], _Waiter] = {}

    async def cancel_waiter(self, task: asyncio.Task[object]) -> bool:
        """S3b5 watcher hook: withdraw a waiting task under the admission lock."""
        async with self._condition:
            waiter = self._waiters.get(task)
            if waiter is not None:
                waiter.cancelled = True
                self._waiters.pop(task, None)
                queue = self._queues[waiter.connection_id]
                if waiter in queue:
                    queue.remove(waiter)
                if waiter.connection_owned:
                    self._connections[waiter.connection_id] -= 1
                    waiter.connection_owned = False
                if waiter.user_owned:
                    self._users[waiter.user_id] -= 1
                    waiter.user_owned = False
                self._condition.notify_all()
                if waiter.acquiring:
                    task.cancel()
                return True
            return False

    @asynccontextmanager
    async def lease(
        self,
        registry: object,
        user_id: int,
        connection_id: int,
        load_row: object,
        budget: EffectiveBudget,
        *,
        deadline: float,
        on_wait: Callable[[], None] | None = None,
        on_lease: Callable[[object], None] | None = None,
        on_release: Callable[[], None] | None = None,
        cancel_lock: asyncio.Lock | None = None,
    ) -> AsyncIterator[object]:
        queue_deadline = monotonic() + budget.queue_timeout_ms / 1000
        task = asyncio.current_task()
        waiter = _Waiter(task, user_id, connection_id)
        lease_context = None
        lease_entered = False
        release_lock = cancel_lock if cancel_lock is not None else asyncio.Lock()

        async def release() -> None:
            async with release_lock:
                try:
                    if lease_entered:
                        await lease_context.__aexit__(None, None, None)
                finally:
                    try:
                        async with self._condition:
                            if waiter in self._queues[connection_id]:
                                self._queues[connection_id].remove(waiter)
                            if waiter.connection_owned:
                                self._connections[connection_id] -= 1
                                waiter.connection_owned = False
                            if waiter.user_owned:
                                self._users[user_id] -= 1
                                waiter.user_owned = False
                            if task is not None:
                                self._waiters.pop(task, None)
                            self._condition.notify_all()
                    finally:
                        if on_release is not None:
                            on_release()

        try:
            if on_wait is not None:
                on_wait()
            async with self._condition:
                if task is not None:
                    self._waiters[task] = waiter
                while self._users[user_id] >= budget.max_concurrent_runs:
                    await self._wait(waiter, queue_deadline, deadline)
                self._check_deadline(waiter, queue_deadline, deadline)
                self._users[user_id] += 1
                waiter.user_owned = True
                self._queues[connection_id].append(waiter)
                while (
                    waiter.cancelled
                    or self._queues[connection_id][0] is not waiter
                    or self._connections[connection_id]
                    >= budget.connection_max_concurrency
                ):
                    await self._wait(waiter, queue_deadline, deadline)
                self._check_deadline(waiter, queue_deadline, deadline)
                self._queues[connection_id].popleft()
                self._connections[connection_id] += 1
                waiter.connection_owned = True
                self._condition.notify_all()
                # Reserve the only admissible registry lease under this lock.
                lease_context = registry.lease(
                    connection_id,
                    load_row,
                    timeout_s=max(0.001, min(queue_deadline, deadline) - monotonic()),
                )
                waiter.acquiring = True
            try:
                connection = await lease_context.__aenter__()
                lease_entered = True
                async with self._condition:
                    if waiter.cancelled:
                        raise StreamError("cancelled")
                    if on_lease is not None:
                        on_lease(connection)
                    if task is not None:
                        self._waiters.pop(task, None)
                    waiter.acquiring = False
            except asyncio.CancelledError:
                if waiter.cancelled:
                    if task is not None:
                        while task.cancelling():
                            task.uncancel()
                    raise StreamError("cancelled") from None
                raise
            except TargetQueueTimeout:
                self._check_deadline(waiter, queue_deadline, deadline)
                raise StreamError("queue_timeout") from None
            except TargetTimeout:
                raise StreamError("timeout") from None
            except (TargetConnectionFailed, TargetInactive, SecretsUnavailable):
                raise StreamError("connection") from None
            yield connection
        finally:
            await shield_cleanup(release())

    async def _wait(
        self, waiter: _Waiter, queue_deadline: float, deadline: float
    ) -> None:
        self._check_deadline(waiter, queue_deadline, deadline)
        try:
            await asyncio.wait_for(
                self._condition.wait(),
                timeout=min(queue_deadline, deadline) - monotonic(),
            )
        except TimeoutError:
            self._check_deadline(waiter, queue_deadline, deadline)

    @staticmethod
    def _check_deadline(
        waiter: _Waiter, queue_deadline: float, deadline: float
    ) -> None:
        if waiter.cancelled:
            raise StreamError("cancelled")
        now = monotonic()
        if now >= deadline and deadline <= queue_deadline:
            raise StreamError("timeout")
        if now >= queue_deadline:
            raise StreamError("queue_timeout")
