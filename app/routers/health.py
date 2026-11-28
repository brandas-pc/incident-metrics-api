"""Kubernetes-compatible liveness and readiness health check endpoints."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/live")
def health_live() -> dict[str, str]:
    """Liveness probe: confirms the Python event loop is responsive without touching the database.

    Keeping liveness decoupled from PostgreSQL prevents Kubernetes from restarting pods during
    transient database maintenance or network blips.
    """
    return {"status": "alive"}


@router.get("/ready", response_model=None)
def health_ready(db: Session = Depends(get_db)) -> dict[str, str] | JSONResponse:
    """Readiness probe: executes a lightweight query to verify database connectivity."""
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "connected"}
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "DATABASE_UNAVAILABLE",
                    "message": "Database connection check failed.",
                }
            },
        )
