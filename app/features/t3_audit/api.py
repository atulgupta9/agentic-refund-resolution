"""GET /audit?case_id= (T3-01, plan §5.5 T3). Behind the API-key check like every other route."""

import logging

import psycopg
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/audit")
def get_audit(request: Request, case_id: str = Query(min_length=1, max_length=128)):
    store = getattr(request.app.state, "audit_store", None)
    if store is None:
        return JSONResponse(
            status_code=503,
            content={"error": "audit_store_not_configured", "message": "Audit store is not configured"},
        )
    try:
        events = store.for_case(case_id)
    except psycopg.Error:
        # Detail goes to the server log (redacted). The client gets no database detail.
        logger.exception("audit read failed for case %s", case_id)
        return JSONResponse(
            status_code=503,
            content={"error": "audit_unavailable", "message": "Audit store is unavailable"},
        )
    return {"case_id": case_id, "events": events}
