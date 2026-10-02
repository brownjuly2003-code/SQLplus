"""The web gate must serve the same URL that its browser opens."""

from __future__ import annotations

import os
import shlex

import pytest

from test_s7a0_playwright_gate import node_json


@pytest.mark.parametrize(
    ("web_url", "hostname", "port"),
    [
        (None, "localhost", "4173"),
        ("http://localhost:5173", "localhost", "5173"),
        ("http://127.0.0.1:6173", "127.0.0.1", "6173"),
    ],
)
def test_preview_server_matches_browser_url(web_url, hostname, port):
    env = dict(os.environ)
    env.pop("SQLPLUS_WEB_URL", None)
    if web_url is not None:
        env["SQLPLUS_WEB_URL"] = web_url
    config = node_json("web/playwright.config.ts", "module.default", env)
    expected_url = web_url or "http://localhost:4173"
    assert config["use"]["baseURL"] == expected_url
    preview = config["webServer"][1]
    assert preview["url"] == expected_url
    command = shlex.split(preview["command"])
    assert command[command.index("--host") + 1] == hostname
    assert command[command.index("--port") + 1] == port
