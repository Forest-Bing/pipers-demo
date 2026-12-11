import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.db.base import Base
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

    # 注册 AI 工具：注册表依赖 import 副作用，启动时补一次
    try:
        from app.modules.ai.registry import load_builtin_tools

        load_builtin_tools()
        log.info("ai tools ready")
    except Exception as exc:
        log.error("ai tools load failed: %s", exc)

    # 建表：幂等，只补缺失的表（项目不用 alembic）。
    # models 必须先导入，否则 metadata 里没有 users，ai_* 的外键解析不到。
    try:
        from app.db import models as _models  # noqa: F401
        from app.db import models_ai as _models_ai  # noqa: F401

        Base.metadata.create_all(engine)
        log.info("schema ready")
    except Exception as exc:
        log.error("schema create failed: %s", exc)

    yield

    engine.dispose()
