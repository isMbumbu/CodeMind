import logging

import redis
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.providers import check_model_provider, get_vector_store
from app.db.session import get_db

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health")
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def readiness(
    response: Response, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> dict[str, object]:
    """Checks each backing service so the UI can show a truthful connection state."""
    checks: dict[str, bool] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:
        logger.exception("Readiness: database check failed")
        checks["database"] = False
    try:
        get_vector_store().client.get_collections()
        checks["vector_store"] = True
    except Exception:
        logger.exception("Readiness: Qdrant check failed")
        checks["vector_store"] = False
    try:
        redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2).ping()
        checks["queue"] = True
    except Exception:
        logger.exception("Readiness: Redis check failed")
        checks["queue"] = False
    checks["model_provider"] = check_model_provider()
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "degraded", "checks": checks}
