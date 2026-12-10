from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.core.config import settings
from app.core.lifespan import lifespan
from app.shared.exceptions import register_exception_handlers


def create_app() -> FastAPI:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="Pipe Inspect API", version="1.0.0", lifespan=lifespan)
    register_exception_handlers(app)

    app.include_router(api_router, prefix="/api")

    # 本地存储驱动：媒体文件走同一个 Vite 代理，前端拿到的是相对 URL
    app.mount(
        "/api/uploads", StaticFiles(directory=settings.upload_dir), name="uploads"
    )
    return app


app = create_app()
