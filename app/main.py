"""CartNova returns and refund service.

S-01 skeleton: FastAPI app with a liveness route. Feature routers are added by
their owners under app/features/ (plan §5.1). API-key middleware is T2's task.
"""

from fastapi import FastAPI

app = FastAPI(title="CartNova Returns & Refund Agent", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    # Liveness only. Deliberately carries no dependency checks and no secrets.
    return {"status": "ok"}
