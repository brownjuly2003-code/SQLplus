"""Keep resource cleanup alive after cancellation of its caller."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

_cleanup_tasks: set[asyncio.Task[object]] = set()


def start_cleanup[T](awaitable: Awaitable[T]) -> asyncio.Task[T]:
    task = asyncio.create_task(awaitable)
    _cleanup_tasks.add(task)

    def forget(done: asyncio.Task[T]) -> None:
        _cleanup_tasks.discard(done)
        if not done.cancelled():
            done.exception()

    task.add_done_callback(forget)
    return task


async def shield_cleanup[T](awaitable: Awaitable[T]) -> T:
    return await asyncio.shield(start_cleanup(awaitable))
