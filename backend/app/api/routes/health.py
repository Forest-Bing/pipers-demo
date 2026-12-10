from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db.session import SessionLocal

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """无鉴权探活。db 不通时返回 503，便于前端与排障脚本一眼看出是库的问题。"""
    try:
        with SessionLocal() as db:
            db.execute(text("select 1"))
    except Exception:
        return JSONResponse(  # type: ignore[return-value]
            status_code=503, content={"status": "degraded", "db": "error"}
        )
    return {"status": "ok", "db": "ok"}
