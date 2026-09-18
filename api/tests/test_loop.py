"""Windows Selector event loop factory used by the serving entrypoint."""

from __future__ import annotations

import asyncio
import sys

import pytest

from sqlplus.loop import (
    install_windows_selector_event_loop_policy,
    loop_factory,
)


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows Selector loop is a Windows runtime requirement",
)
def test_entrypoint_loop_factory_creates_selector_event_loop() -> None:
    previous = asyncio.get_event_loop_policy()
    try:
        install_windows_selector_event_loop_policy()
        loop = loop_factory()
        try:
            assert isinstance(loop, asyncio.SelectorEventLoop)
            assert not isinstance(loop, asyncio.ProactorEventLoop)
        finally:
            loop.close()
    finally:
        asyncio.set_event_loop_policy(previous)
