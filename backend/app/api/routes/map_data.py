"""地图读接口：pipelines / keypoints / marks。

决策 7 与 M8：后端**不做聚合**，只做 bbox 过滤 + zoom 门槛 + 条数上限，原始点直接返回。
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.api.dependencies import CurrentUser, DbSession
from app.db.models import Keypoint, Mark, Pipeline
from app.schemas.map_data import KeypointOut, MarkOut, PipelineOut

router = APIRouter(tags=["map"])

# 低于该级别直接 413，前端弹「请放大地图查看」
MIN_ZOOM = 12
# 单次返回上限（决策 7）
MAX_MARKS = 500

KeypointTypeFilter = Literal["all", "stake", "stake-test", "valve"]
MarkKindFilter = Literal["all", "alert", "info"]


def _parse_bbox(raw: str) -> tuple[float, float, float, float]:
    """`minLng,minLat,maxLng,maxLat`（GCJ-02）。格式不对一律 422，不做猜测。"""
    parts = raw.split(",")
    if len(parts) != 4:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="bbox 格式应为 minLng,minLat,maxLng,maxLat",
        )
    try:
        min_lng, min_lat, max_lng, max_lat = (float(p) for p in parts)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="bbox 四个分量必须都是数字",
        ) from None
    if min_lng > max_lng or min_lat > max_lat:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="bbox 的最小值不能大于最大值",
        )
    return min_lng, min_lat, max_lng, max_lat


@router.get("/pipelines", response_model=list[PipelineOut])
def list_pipelines(db: DbSession, _: CurrentUser) -> list[PipelineOut]:
    rows = db.scalars(select(Pipeline).order_by(Pipeline.code)).all()
    return [PipelineOut.from_model(row) for row in rows]


@router.get("/keypoints", response_model=list[KeypointOut])
def list_keypoints(
    db: DbSession,
    _: CurrentUser,
    type: KeypointTypeFilter | None = Query(None, description="all 或不传即全量"),
) -> list[KeypointOut]:
    """关键点量级小（种子 20 条），一次全量返回；筛选/聚合都在前端做（M8）。"""
    stmt = select(Keypoint).order_by(Keypoint.code)
    if type and type != "all":
        stmt = stmt.where(Keypoint.type == type)
    rows = db.scalars(stmt).all()
    return [KeypointOut.from_model(row) for row in rows]


@router.get("/marks", response_model=list[MarkOut])
def list_marks(
    db: DbSession,
    _: CurrentUser,
    zoom: float | None = Query(None, description="当前地图缩放级别，<12 返回 413"),
    bbox: str | None = Query(None, description="minLng,minLat,maxLng,maxLat"),
    kind: MarkKindFilter | None = Query(None),
) -> list[MarkOut]:
    if zoom is not None and zoom < MIN_ZOOM:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="当前缩放级别过低，请放大地图查看（12 级及以上）",
        )

    stmt = select(Mark).order_by(Mark.created_at.desc()).limit(MAX_MARKS)
    if kind and kind != "all":
        stmt = stmt.where(Mark.kind == kind)
    if bbox:
        min_lng, min_lat, max_lng, max_lat = _parse_bbox(bbox)
        stmt = stmt.where(
            Mark.lng >= min_lng,
            Mark.lng <= max_lng,
            Mark.lat >= min_lat,
            Mark.lat <= max_lat,
        )

    rows = db.scalars(stmt).unique().all()
    return [MarkOut.from_model(row) for row in rows]


@router.get("/marks/{mark_id}", response_model=MarkOut)
def get_mark(mark_id: uuid.UUID, db: DbSession, _: CurrentUser) -> MarkOut:
    mark = db.get(Mark, mark_id)
    if mark is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="标记不存在或已被删除"
        )
    return MarkOut.from_model(mark)
