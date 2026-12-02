"""CartNova returns and refund service.

build_app() makes the app. The module-level `app` is what uvicorn serves (app.main:app).

T2-04: every route needs the X-API-Key header except /health. The check runs before routing, so an
unknown path without a key gets 401, not 404. If the key is unset or empty, every keyed route is
refused (fail closed). Log redaction is installed here, so every log record is redacted.

T3-01: when a Postgres audit store is given, the graph's audit events are written to it during the
app's lifespan (uvicorn runs it; plain TestClient use does not), and GET /audit reads it.
"""

from __future__ import annotations

import hmac
import os
import re
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.features.c1_orders.router import router as c1_router
from app.features.c4_demo.router import router as c4_router
from app.features.c2_intake.cases import router as c2_cases_router
from app.features.c2_intake.router import router as c2_router
from app.features.c3_status.handoff import router as c3_handoff_router
from app.features.c3_status.router import router as c3_router
from app.features.c5_policy.router import router as c5_router
from app.features.d1_eligibility.router import router as d1_router
from app.features.d2_resolution.router import router as d2_router
from app.features.d3_logistics.router import router as d3_router
from app.features.customer_web.router import router as customer_web_router
from app.features.o1_console.router import router as o1_router
from app.features.o2_observability.router import router as o2_router
from app.features.o2_observability.tracing import disable_if_no_key
from app.features.t3_audit.api import router as audit_router
from app.features.t3_audit.sink import store_sink
from app.features.t3_audit.store import AuditStore
from app.shared.audit import reset_audit_sink, set_audit_sink
from app.shared.redaction import install_log_redaction

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
CONSOLE_DIR = WEB_DIR / "console"

# Paths that need no key. Liveness only, with no secrets (S-01).
OPEN_PATHS = frozenset({"/health"})
# Browser routes: authenticated by the customer session cookie (c1_orders.router), not the API key.
# The route itself checks the session, so the key never has to reach the browser.
SESSION_PATHS = frozenset({"/session"})
SESSION_PATH_RE = re.compile(
    r"^/(customers/[^/]+/orders|orders/[^/]+"
    # customer_web.router (/my): the customer's own returns. Exact shapes only, as above.
    r"|my/(orders|notifications|returns)"
    r"|my/returns/[^/]+(/(reason|condition|evidence|eligibility|slots|resolution|handoff|ask))?)$")
# O1: the supervisor console's static files (HTML, JS, CSS, no data). Its API calls still need the key.
CONSOLE_UI = "/console-ui"
# C1 to C4: the web pages' static files (the offline prototype at /web/, the live shop at /web/shop/).
# No data is served here; the shop's API calls use the session cookie, and the demo bar the key.
WEB_UI = "/web"


class ApiKeyMiddleware:
    """Pure ASGI middleware: checks X-API-Key before routing. Reads the key from app.state each time."""

    def __init__(self, app: ASGIApp, state) -> None:
        self.app = app
        self._state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # lifespan and websocket scopes have no "path"; check the type first
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path in OPEN_PATHS or path in SESSION_PATHS or SESSION_PATH_RE.match(path):
            await self.app(scope, receive, send)
            return
        if path == CONSOLE_UI or path.startswith(CONSOLE_UI + "/") or path == WEB_UI or path.startswith(WEB_UI + "/"):
            await self.app(scope, receive, send)
            return

        expected = getattr(self._state, "api_key", None)
        provided = ""
        for name, value in scope["headers"]:
            if name == b"x-api-key":
                provided = value.decode("latin-1")
                break

        # Fail closed: no configured key means nothing keyed is reachable. The key is never echoed.
        if not expected or not provided or not hmac.compare_digest(provided.encode(), expected.encode()):
            response = JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "message": "A valid X-API-Key header is required"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def build_app(api_key: Optional[str], audit_store: Optional[AuditStore] = None,
              session_secret: Optional[str] = None) -> FastAPI:
    install_log_redaction()
    disable_if_no_key()  # once at startup: LangSmith off unless a key is set

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if audit_store is not None:
            set_audit_sink(store_sink(audit_store))
        try:
            yield
        finally:
            if audit_store is not None:
                reset_audit_sink()

    app = FastAPI(title="CartNova Returns & Refund Agent", version="0.1.0", lifespan=lifespan)
    app.state.api_key = api_key
    app.state.audit_store = audit_store
    app.state.session_secret = session_secret
    app.add_middleware(ApiKeyMiddleware, state=app.state)

    app.include_router(c1_router)
    app.include_router(c2_cases_router)
    app.include_router(c2_router)
    app.include_router(c3_router)
    app.include_router(c3_handoff_router)
    app.include_router(c4_router)
    app.include_router(c5_router)
    app.include_router(d1_router)
    app.include_router(d2_router)
    app.include_router(d3_router)
    app.include_router(audit_router)
    app.include_router(o1_router)
    app.include_router(customer_web_router)
    app.include_router(o2_router)
    app.mount(CONSOLE_UI, StaticFiles(directory=str(CONSOLE_DIR), html=True), name="console-ui")
    app.mount(WEB_UI, StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    @app.get("/health")
    def health() -> dict[str, str]:
        # Liveness only. Deliberately carries no dependency checks and no secrets.
        return {"status": "ok"}

    return app


def _audit_store_from_env() -> Optional[AuditStore]:
    url = os.environ.get("DATABASE_URL")
    return AuditStore(url) if url else None


app = build_app(os.environ.get("APP_API_KEY"), audit_store=_audit_store_from_env(),
                session_secret=os.environ.get("APP_SESSION_SECRET"))
