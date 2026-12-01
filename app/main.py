"""CartNova returns and refund service.

S-01 skeleton: FastAPI app with a liveness route. Feature routers are added by
their owners under app/features/ (plan §5.1). API-key middleware is T2's task.
"""

from fastapi import FastAPI

from app.features.c5_policy.router import router as c5_router
from app.features.d1_eligibility.router import router as d1_router
from app.features.d2_resolution.router import router as d2_router
from app.features.d3_logistics.router import router as d3_router

app = FastAPI(title="CartNova Returns & Refund Agent", version="0.1.0")
app.include_router(c5_router)
app.include_router(d1_router)
app.include_router(d2_router)
app.include_router(d3_router)


@app.get("/health")
def health() -> dict[str, str]:
    # Liveness only. Deliberately carries no dependency checks and no secrets.
    return {"status": "ok"}
