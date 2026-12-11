from fastapi import APIRouter

from app.api.routes import admin, ai, auth, health, map_data, marks, uploads

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(map_data.router)
api_router.include_router(marks.router)
api_router.include_router(uploads.router)
api_router.include_router(admin.router)
api_router.include_router(ai.router)
