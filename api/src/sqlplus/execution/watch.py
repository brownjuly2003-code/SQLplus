"""Independent disconnect, deadline, and shutdown ownership for committed runs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic

from sqlplus.execution.admission import AdmissionQueue
from sqlplus.execution.runs import RunRow, TerminalOutcome, finish_run_async

# After cancel_safe() an active body may still end its own response: the
# timeout trailer of a deadline, or, for a shutdown whose client is still
# connected, the 499 envelope or the cancelled trailer. A body that does not
# settle in time is cancelled; the shutdown window fits the wait of drain().
_DEADLINE_SETTLE_SECONDS = 4.0
_SHUTDOWN_SETTLE_SECONDS = 2.0
_CANCEL_WAIT_SECONDS = 4.0


class RunSupervisor:
    def __init__(self) -> None:
        self._condition = asyncio.Condition()
        self._pending = 0
        self._runs: set[RunWatcher] = set()
        self.draining = False

    async def reserve(self) -> bool:
        async with self._condition:
            if self.draining:
                return False
            self._pending += 1
            return True

    async def release_reservation(self) -> None:
        async with self._condition:
            self._pending -= 1
            self._condition.notify_all()

    async def register(self, watcher: RunWatcher) -> bool:
        async with self._condition:
            self._pending -= 1
            self._runs.add(watcher)
            accepting = not self.draining
            if accepting:
                watcher.start()
            else:
                watcher.cause = "shutdown"
            self._condition.notify_all()
            return accepting

    async def forget(self, watcher: RunWatcher) -> None:
        async with self._condition:
            self._runs.discard(watcher)
            self._condition.notify_all()

    async def begin_drain(self) -> None:
        async with self._condition:
            self.draining = True
            self._condition.notify_all()

    async def drain(self, grace_seconds: float = 30.0) -> None:
        await self.begin_drain()
        try:
            async with asyncio.timeout(grace_seconds):
                async with self._condition:
                    await self._condition.wait_for(
                        lambda: self._pending == 0 and not self._runs
                    )
                return
        except TimeoutError:
            pass
        async with self._condition:
            remaining = tuple(self._runs)
        for watcher in remaining:
            watcher.cancel("shutdown")
        try:
            async with asyncio.timeout(_CANCEL_WAIT_SECONDS):
                async with self._condition:
                    await self._condition.wait_for(
                        lambda: self._pending == 0 and not self._runs
                    )
        except TimeoutError:
            # The exit goes on: a run whose cleanup outlasts the wait stays
            # running, and the reaper finishes it (EXEC_PIPELINE §11.3).
            pass


class RunWatcher:
    def __init__(
        self,
        *,
        supervisor: RunSupervisor,
        run: RunRow,
        committed_monotonic: float,
        admission: AdmissionQueue,
        assist_pool: object,
        receive: Callable[[], Awaitable[dict[str, object]]],
    ) -> None:
        self.supervisor = supervisor
        self.run = run
        self.started = committed_monotonic
        self.deadline = (
            committed_monotonic + (run.deadline_at - run.started_at).total_seconds()
        )
        self.admission = admission
        self.assist_pool = assist_pool
        self.receive = receive
        self.cause: str | None = None
        self._operation: asyncio.Task[object] | None = asyncio.current_task()
        self._monitor_task: asyncio.Task[None] | None = None
        self._cancel_task: asyncio.Task[None] | None = None
        self._target: object | None = None
        self.cancel_lock = asyncio.Lock()
        self._lease_active = False
        self._released = asyncio.Event()
        self._finished = asyncio.Event()
        self._stream: object | None = None

    def start(self) -> None:
        self._monitor_task = asyncio.create_task(self._monitor())

    def bind_operation(self) -> None:
        self._operation = asyncio.current_task()

    def bind_stream(self, stream: object) -> None:
        self._stream = stream

    def waiting(self) -> None:
        self._lease_active = True

    def leased(self, target: object) -> None:
        self._target = target

    def released(self) -> None:
        self._target = None
        self._released.set()

    def error_class(self, error_class: str) -> str:
        if self.cause is None or error_class == "connection":
            return error_class
        return "timeout" if self.cause == "deadline" else "cancelled"

    def cancel(self, cause: str) -> None:
        if self.cause is not None or self._finished.is_set():
            return
        self.cause = cause
        self._cancel_task = asyncio.create_task(self._cancel())

    async def reject_shutdown(self) -> None:
        try:
            await self._write_terminal()
        finally:
            await self.supervisor.forget(self)
            self._finished.set()

    async def _disconnect(self) -> float:
        while True:
            message = await self.receive()
            if message["type"] == "http.disconnect":
                return monotonic()

    async def _deadline(self) -> float:
        await asyncio.sleep(max(0, self.deadline - monotonic()))
        return monotonic()

    async def _monitor(self) -> None:
        disconnect = asyncio.create_task(self._disconnect())
        deadline = asyncio.create_task(self._deadline())
        try:
            done, _ = await asyncio.wait(
                (disconnect, deadline), return_when=asyncio.FIRST_COMPLETED
            )
            if self.cause is None:
                if disconnect in done and deadline in done:
                    cause = (
                        "disconnect"
                        if disconnect.result() <= deadline.result()
                        else "deadline"
                    )
                else:
                    cause = "disconnect" if disconnect in done else "deadline"
                self.cancel(cause)
        finally:
            disconnect.cancel()
            deadline.cancel()
            await asyncio.gather(disconnect, deadline, return_exceptions=True)

    async def _cancel(self) -> None:
        try:
            operation = self._operation
            waiting = (
                await self.admission.cancel_waiter(operation)
                if operation is not None
                else False
            )
            if not waiting:
                async with self.cancel_lock:
                    target = self._target
                    if target is not None:
                        try:
                            await target.cancel_safe()
                        except Exception:  # noqa: BLE001
                            try:
                                await target.close()
                            except Exception:  # noqa: BLE001, S110
                                pass
                operation = self._operation
                if (
                    operation is not None
                    and not operation.done()
                    and (target is not None or not self._lease_active)
                ):
                    if self.cause in ("deadline", "shutdown") and target is not None:
                        done, _ = await asyncio.wait(
                            (operation,),
                            timeout=_DEADLINE_SETTLE_SECONDS
                            if self.cause == "deadline"
                            else _SHUTDOWN_SETTLE_SECONDS,
                        )
                        if not done:
                            operation.cancel()
                    else:
                        operation.cancel()
            if operation is not None and operation is not asyncio.current_task():
                await asyncio.gather(operation, return_exceptions=True)
            if self._lease_active:
                if (
                    operation is not None
                    and operation.done()
                    and self._stream is not None
                ):
                    try:
                        await self._stream.aclose()
                    except Exception:  # noqa: BLE001, S110
                        pass
                await self._released.wait()
            await self._write_terminal()
        finally:
            await self.supervisor.forget(self)
            self._finished.set()

    async def _write_terminal(self) -> None:
        count = getattr(self._stream, "_sent_count", 0)
        byte_count = getattr(self._stream, "_sent_bytes", 0)
        async with self.assist_pool.connection() as connection:
            await finish_run_async(
                connection,
                self.run.trace_id,
                TerminalOutcome(
                    "failed" if self.cause == "deadline" else "cancelled",
                    None,
                    "timeout" if self.cause == "deadline" else "cancelled",
                    count,
                    byte_count,
                    max(0, int((monotonic() - self.started) * 1000)),
                ),
            )

    async def close(self) -> None:
        if self.cause is not None:
            if asyncio.current_task() is not self._operation:
                await self._finished.wait()
            return
        if self._finished.is_set():
            return
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            await asyncio.gather(self._monitor_task, return_exceptions=True)
        await self.supervisor.forget(self)
        self._finished.set()

    async def wait_finished(self) -> None:
        await self._finished.wait()
