"""Export endpoint (docs/API.md «Export»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router
from sqlplus.routes.run import EXECUTION_ERRORS

router = stub_router(
    "export",
    [Op("POST", "/api/v1/reports/{slug}/export", 200, EXECUTION_ERRORS)],
)
