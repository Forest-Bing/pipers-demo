"""上传与标记写入的入参。字段名与前端 `MarkInput` 对齐。"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class AudioIn(BaseModel):
    url: str
    duration: int | None = None
    size: int | None = None


class UploadOut(BaseModel):
    """上传只返回相对 URL，前端拿到的就是 `<img src>` / `<audio src>` 能直接用的值。"""

    url: str


class MarkCreate(BaseModel):
    kind: Literal["alert", "info"]
    lng: float
    lat: float
    description: str
    keypointId: uuid.UUID | None = None
    photos: list[str] = Field(default_factory=list)
    audio: AudioIn | None = None


class MarkUpdate(BaseModel):
    """只允许改描述与**追加**附件（决策 D3：不能替换/删除他人已上传的附件）。"""

    description: str | None = None
    photos: list[str] | None = None
    audio: AudioIn | None = None
