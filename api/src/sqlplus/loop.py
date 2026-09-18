"""Windows Selector event loop for async psycopg 3.3."""

from __future__ import annotations

import asyncio
import selectors
import sys


def install_windows_selector_event_loop_policy() -> None:
    """Install Selector policy before any loop exists. No-op off Windows."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def loop_factory() -> asyncio.AbstractEventLoop:
    """Loop factory used by the serving entrypoint."""
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop(selectors.SelectSelector())
    return asyncio.new_event_loop()
