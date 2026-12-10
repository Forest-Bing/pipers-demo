import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.db.session import engine

log = logging.getLogger("pipe.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # RDS Serverless 会自动暂停，这里预热一次，把 3–8s 唤醒挡在启动阶段
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        log.info("database ready")
    except Exception as exc:  # 起不来也要能启动，/api/health 会如实报错
        log.error("database warmup failed: %s", exc)

    yield

    engine.dispose()
