"""O2 endpoint: the LangSmith traces for one case, so the console's case view can link to them."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.features.o2_observability.tracing import project_name, run_url, runs_for_case, tracing_enabled

router = APIRouter(tags=["o2-observability"])


@router.get("/observability/cases/{case_id}/traces")
def case_traces(case_id: str, links: bool = Query(False, description="look up LangSmith URLs (one API read per run)")) -> dict:
    runs = runs_for_case(case_id)
    if not runs:
        raise HTTPException(404, {"error": "no_traces", "message": f"no graph run recorded for {case_id} in this process"})
    if links:
        for r in runs:
            r["link"] = run_url(r["run_id"]) if r["traced"] else None
    return {"case_id": case_id, "tracing_enabled": tracing_enabled(), "project": project_name(), "runs": runs}
