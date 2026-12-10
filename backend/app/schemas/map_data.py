"""地图读接口出参。字段与前端 `mock/types.ts` 的 Pipeline / Keypoint / Mark 一一对应。

`Mark.title` / `Mark.distance` / `Mark.time` 是**派生字段**，仍由前端 `api/index.ts` 的 `decorate()`
计算，这里只提供原料：keypointCode/Name/Type、createdAt、lng/lat。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.db.models import Keypoint, Mark, Pipeline


class PipelineOut(BaseModel):
    id: str
    code: str
    name: str
    company: str | None = None
    """顶点串 [[lng,lat], ...]，GCJ-02（plan M1）"""
    path: list[list[float]]

    @classmethod
    def from_model(cls, row: Pipeline) -> "PipelineOut":
        return cls(
            id=str(row.id),
            code=row.code,
            name=row.name,
            company=row.company,
            path=row.path,
        )


class KeypointOut(BaseModel):
    id: str
    type: str
    code: str
    name: str
    lng: float
    lat: float
    pipelineId: str | None = None

    @classmethod
    def from_model(cls, row: Keypoint) -> "KeypointOut":
        return cls(
            id=str(row.id),
            type=row.type,
            code=row.code,
            name=row.name,
            lng=row.lng,
            lat=row.lat,
            pipelineId=str(row.pipeline_id) if row.pipeline_id else None,
        )


class AudioOut(BaseModel):
    url: str
    duration: int | None = None
    size: int | None = None


class MarkOut(BaseModel):
    id: str
    kind: str
    lng: float
    lat: float
    description: str
    keypointId: str | None = None
    keypointCode: str | None = None
    keypointName: str | None = None
    keypointType: str | None = None
    creatorId: str
    creatorName: str
    creatorPosition: str
    createdAt: datetime
    updatedAt: datetime | None = None
    """图片相对 URL 列表，顺序按上传先后；`PhotoGrid` 直接吃 string[]"""
    photos: list[str] = []
    audio: AudioOut | None = None

    @classmethod
    def from_model(cls, row: Mark) -> "MarkOut":
        images = sorted(
            (a for a in row.attachments if a.type == "image"),
            # created_at 理论上都有 server_default；给个兜底键，避免新建记录未 flush 时排序报错
            key=lambda a: a.created_at.timestamp() if a.created_at else 0.0,
        )
        audio_row = next((a for a in row.attachments if a.type == "audio"), None)
        keypoint = row.keypoint
        return cls(
            id=str(row.id),
            kind=row.kind,
            lng=row.lng,
            lat=row.lat,
            description=row.description,
            keypointId=str(row.keypoint_id) if row.keypoint_id else None,
            keypointCode=keypoint.code if keypoint else None,
            keypointName=keypoint.name if keypoint else None,
            keypointType=keypoint.type if keypoint else None,
            creatorId=str(row.created_by_id),
            creatorName=row.creator.name if row.creator else "",
            creatorPosition=row.creator.position if row.creator else "",
            createdAt=row.created_at,
            updatedAt=row.updated_at,
            photos=[a.url for a in images],
            audio=(
                AudioOut(url=audio_row.url, duration=audio_row.duration, size=audio_row.size)
                if audio_row
                else None
            ),
        )
