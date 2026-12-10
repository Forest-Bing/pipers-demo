"""一个 multipart 上传接口（决策 10 / D16）。落地本地磁盘，返回相对 URL。

大小与类型都在应用层校验：单图 ≤1MB、单录音 ≤5MB（M7）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.api.dependencies import CurrentUser
from app.core.config import settings
from app.schemas.marks import UploadOut
from app.services.storage import get_storage

router = APIRouter(tags=["uploads"])

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}
AUDIO_SUFFIXES = {".webm", ".ogg", ".mp3", ".m4a", ".wav", ".aac"}

# 浏览器实际会传的 content-type → 落盘后缀
CONTENT_TYPE_SUFFIX = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heic",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/aac": ".aac",
}

MAX_MB = {"image": settings.max_image_mb, "audio": settings.max_audio_mb}
LABEL = {"image": "图片", "audio": "录音"}


def _resolve_suffix(file: UploadFile, kind: str) -> str:
    """先看 content-type，再退回文件名后缀；两者都不在白名单里就 415。"""
    suffix = CONTENT_TYPE_SUFFIX.get((file.content_type or "").lower())
    if suffix is None:
        suffix = Path(file.filename or "").suffix.lower()
    if suffix == ".jpeg":
        suffix = ".jpg"
    allowed = IMAGE_SUFFIXES if kind == "image" else AUDIO_SUFFIXES
    if suffix not in allowed:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"不支持的{LABEL[kind]}格式：{suffix or file.content_type or '未知'}",
        )
    return suffix


@router.post("/uploads", response_model=UploadOut)
def upload(
    user: CurrentUser,
    file: UploadFile = File(..., description="单个文件"),
    media_type: Literal["image", "audio"] = Form(..., alias="type"),
) -> UploadOut:
    # 用 file.file.read() 而不是 await file.read()：保持同步端点，别占事件循环
    blob = file.file.read()
    if not blob:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="文件为空"
        )

    limit = MAX_MB[media_type] * 1024 * 1024
    if len(blob) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"{LABEL[media_type]}不能超过 {MAX_MB[media_type]}MB",
        )

    key = get_storage().save(blob, _resolve_suffix(file, media_type))
    return UploadOut(url=get_storage().url_for(key))
