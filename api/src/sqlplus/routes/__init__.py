"""Routers for every docs/API.md index row except health (see sqlplus.app)."""

from __future__ import annotations

from fastapi import FastAPI

from sqlplus.routes import admin, auth, authoring, catalog, export, extensions, run


def include_routers(app: FastAPI) -> None:
    for module in (auth, catalog, run, export, authoring, admin, extensions):
        app.include_router(module.router)
