"""标记写入：创建 / 编辑 / 删除（决策 D2/D3，plan S5）。

权限：创建者或管理员；删除是硬删除 + 级联附件 + 删磁盘文件 + 审计。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Response, status

from app.api.dependencies import CurrentUser, DbSession
from app.db.models import Attachment, Keypoint, Mark, User
from app.schemas.marks import MarkCreate, MarkUpdate
from app.schemas.map_data import MarkOut
from app.services import audit
from app.services.storage import get_storage

router = APIRouter(prefix="/marks", tags=["marks"])

UPLOAD_URL_PREFIX = "/api/uploads/"
MAX_PHOTOS = 9


def _validate_attachment_urls(urls: list[str]) -> None:
    """只接受本服务上传返回的相对路径，挡掉任意外链。"""
    for url in urls:
        if not url.startswith(UPLOAD_URL_PREFIX):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="附件地址必须是本服务上传返回的 /api/uploads/... 相对路径",
            )


def _assert_owner_or_admin(mark: Mark, user: User) -> None:
    if user.role == "admin":
        return
    if mark.created_by_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="没有权限操作他人创建的记录"
        )


@router.post("", response_model=MarkOut, status_code=status.HTTP_201_CREATED)
def create_mark(payload: MarkCreate, db: DbSession, user: CurrentUser) -> MarkOut:
    description = payload.description.strip()
    if not description:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="描述不能为空"
        )
    if len(payload.photos) > MAX_PHOTOS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"最多 {MAX_PHOTOS} 张照片",
        )
    _validate_attachment_urls(payload.photos)
    if payload.audio is not None:
        _validate_attachment_urls([payload.audio.url])

    if payload.keypointId is not None and db.get(Keypoint, payload.keypointId) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="关键点不存在"
        )

    mark = Mark(
        kind=payload.kind,
        lng=payload.lng,
        lat=payload.lat,
        description=description,
        keypoint_id=payload.keypointId,
        created_by_id=user.id,
    )
    for url in payload.photos:
        mark.attachments.append(Attachment(type="image", url=url))
    if payload.audio is not None:
        mark.attachments.append(
            Attachment(
                type="audio",
                url=payload.audio.url,
                duration=payload.audio.duration,
                size=payload.audio.size,
            )
        )

    db.add(mark)
    db.flush()
    audit.record(
        db,
        actor_id=user.id,
        action="create",
        target_type="mark",
        target_id=str(mark.id),
        detail=f"新建{'警告' if mark.kind == 'alert' else '普通信息'}标记：{description[:24]}",
    )
    db.commit()
    db.refresh(mark)
    return MarkOut.from_model(mark)


@router.patch("/{mark_id}", response_model=MarkOut)
def update_mark(
    mark_id: uuid.UUID, payload: MarkUpdate, db: DbSession, user: CurrentUser
) -> MarkOut:
    mark = db.get(Mark, mark_id)
    if mark is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="标记不存在或已被删除"
        )
    _assert_owner_or_admin(mark, user)

    touched: list[str] = []

    if payload.description is not None:
        description = payload.description.strip()
        if not description:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="描述不能为空"
            )
        if description != mark.description:
            mark.description = description
            touched.append("描述")

    if payload.photos:
        _validate_attachment_urls(payload.photos)
        existing = {a.url for a in mark.attachments if a.type == "image"}
        fresh = [url for url in payload.photos if url not in existing]
        if len(existing) + len(fresh) > MAX_PHOTOS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"最多 {MAX_PHOTOS} 张照片",
            )
        for url in fresh:
            mark.attachments.append(Attachment(type="image", url=url))
        if fresh:
            touched.append(f"{len(fresh)} 张照片")

    if payload.audio is not None:
        _validate_attachment_urls([payload.audio.url])
        if any(a.type == "audio" for a in mark.attachments):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="该标记已有录音，不能替换"
            )
        mark.attachments.append(
            Attachment(
                type="audio",
                url=payload.audio.url,
                duration=payload.audio.duration,
                size=payload.audio.size,
            )
        )
        touched.append("1 段录音")

    if touched:
        mark.updated_at = datetime.now(timezone.utc)
        audit.record(
            db,
            actor_id=user.id,
            action="update",
            target_type="mark",
            target_id=str(mark.id),
            detail=f"编辑标记（{'、'.join(touched)}）：{mark.description[:24]}",
        )
        db.commit()

    db.refresh(mark)
    return MarkOut.from_model(mark)


@router.delete("/{mark_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mark(mark_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Response:
    mark = db.get(Mark, mark_id)
    if mark is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="标记不存在或已被删除"
        )
    _assert_owner_or_admin(mark, user)

    urls = [a.url for a in mark.attachments]
    summary = mark.description[:24]
    audit.record(
        db,
        actor_id=user.id,
        action="delete",
        target_type="mark",
        target_id=str(mark.id),
        detail=f"删除标记：{summary}",
    )
    # FK ON DELETE CASCADE 负责 attachments；ORM 的 delete-orphan 也会带上
    db.delete(mark)
    db.commit()

    # 先落库再删文件：反过来一旦 commit 失败，文件已经没了
    for url in urls:
        get_storage().delete_by_url(url)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
