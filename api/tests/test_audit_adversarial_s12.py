"""S12-AUDIT-01: hostile request metadata and concurrent trace isolation."""

from __future__ import annotations

import asyncio
import json
from urllib.parse import quote
from uuid import UUID

import httpx2 as httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from sqlplus.app import TRACE_HEADER, create_app, request_trace_id
from sqlplus.log import ALLOWED_FIELDS, emit
from sqlplus.strict_json import read_strict_body

SENTINEL = "s12-private-audit-sentinel"
SPOOF = "11111111-1111-4111-8111-111111111111"


class CountBody(BaseModel):
    count: int


@pytest.mark.parametrize(
    "payload",
    [
        SENTINEL + '\r\n{"severity":"info","message_key":"forged"}',
        SENTINEL + "\u2028\u2029",
        SENTINEL + "\x1b[2J\x00",
        SENTINEL + "' OR 1=1; --",
    ],
)
@pytest.mark.parametrize(
    "case,status", [("ok", 200), ("missing", 404), ("body", 400), ("boom", 500)]
)
def test_request_metadata_never_becomes_log_content(capsys, payload, case, status):
    app = create_app()

    @app.get("/__audit/ok/{value}")
    async def ok(value: str):
        return {"ok": True}

    @app.post("/__audit/body")
    async def body(request: Request):
        await read_strict_body(request, CountBody)
        return {"ok": True}

    @app.get("/__audit/boom")
    async def boom():
        raise RuntimeError(payload)

    path = f"/__audit/{case}"
    if case in {"ok", "missing"}:
        path += "/" + quote(payload, safe="")
    capsys.readouterr()
    # No lifespan or DB: exercise production logging/error middleware directly.
    client = TestClient(app)
    response = client.request(
        "POST" if case == "body" else "GET",
        path,
        params={"private": payload},
        json={"count": payload},
        headers={
            TRACE_HEADER: SPOOF,
            "traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
            "X-Request-ID": SENTINEL,
            "User-Agent": SENTINEL,
            "Authorization": "Bearer " + SENTINEL,
            "Cookie": "__Host-sqlplus_session=" + SENTINEL,
            "X-Forwarded-For": "192.0.2.123",
        },
    )
    captured = capsys.readouterr()
    assert response.status_code == status
    trace = response.headers[TRACE_HEADER]
    assert UUID(trace).version == 4 and trace != SPOOF
    assert SENTINEL not in response.text + captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err
    records = [json.loads(line) for line in captured.out.splitlines()]
    assert len(records) == 1
    record = records[0]
    assert set(record) <= ALLOWED_FIELDS
    assert record["trace_id"] == trace
    assert record["status"] == status
    assert record["message_key"] == (
        "http.unhandled" if case == "boom" else "http.access"
    )
    assert "192.0.2.123" not in captured.out
    assert SPOOF not in captured.out
    if case == "ok":
        assert record["route"] == "/__audit/ok/{value}"
    elif case == "missing":
        assert "route" not in record
    else:
        assert response.json()["trace_id"] == trace


def test_concurrent_requests_keep_their_own_trace_and_clear_context(capsys):
    app = create_app()
    total = 8
    capsys.readouterr()

    async def scenario():
        entered = 0
        barrier = asyncio.Event()

        @app.get("/__audit/concurrent/{number}")
        async def route(request: Request, number: int):
            nonlocal entered
            entered += 1
            if entered == total:
                barrier.set()
            await asyncio.wait_for(barrier.wait(), timeout=5)
            emit(severity="info", message_key="audit.concurrent", count=number)
            return {"trace_id": request_trace_id(request), "number": number}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://audit.test"
        ) as client:
            responses = await asyncio.gather(
                *[
                    client.get(
                        f"/__audit/concurrent/{n}", headers={TRACE_HEADER: SPOOF}
                    )
                    for n in range(total)
                ]
            )
            # Same task as the request: catches a missing middleware reset.
            sequential = await client.get("/health/live")
            assert sequential.status_code == 200
            emit(severity="info", message_key="audit.after")
        return responses

    responses = asyncio.run(scenario())
    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.splitlines()]
    traced = [r for r in records if r["message_key"] == "audit.concurrent"]
    accesses = [r for r in records if r.get("route") == "/__audit/concurrent/{number}"]
    assert len(traced) == len(accesses) == total
    traces = set()
    for number, response in enumerate(responses):
        assert response.status_code == 200
        trace = response.headers[TRACE_HEADER]
        assert UUID(trace).version == 4 and trace != SPOOF
        assert response.json() == {"trace_id": trace, "number": number}
        assert [r["trace_id"] for r in traced if r["count"] == number] == [trace]
        assert sum(r["trace_id"] == trace for r in accesses) == 1
        traces.add(trace)
    assert len(traces) == total
    after = [r for r in records if r["message_key"] == "audit.after"]
    assert len(after) == 1 and "trace_id" not in after[0]
