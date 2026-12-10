"""管理端三个分页读接口：users / marks / audit-logs。

真分页（count + offset/limit），不做内存全量筛选 —— UsersPage / MarksPage 在 S7 改为服务端查询。
"""

from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import AdminUser, DbSession, require_admin
from app.core.security import hash_password
from app.db.models import AuditLog, Keypoint, Mark, User
from app.schemas.map_data import MarkOut
from app.schemas.user import AuditLogOut, PasswordOut, UserCreate, UserOut, UserUpdate
from app.services import audit
from app.shared.pagination import Page, paginate

# 重置密码用的字符集：去掉易混的 0/O/1/l/I
PASSWORD_CHARS = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PASSWORD_LENGTH = 8

# 整个前缀都要求 admin：非管理员访问任意 /api/admin/* 都是 403
router = APIRouter(
    prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)]
)


def _total(db: Session, stmt: Select) -> int:
    """对已带 where 的 select 求总数；必须在加 order_by/limit 之前调用。"""
    return db.scalar(select(func.count()).select_from(stmt.subquery())) or 0


@router.get("/users", response_model=Page[UserOut])
def list_users(
    db: DbSession,
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    keyword: str | None = Query(None, description="匹配姓名或手机号"),
    position: str | None = None,
    status: Literal["active", "disabled"] | None = None,
    createdFrom: date | None = Query(None, description="创建日期下限（含当天）"),
    createdTo: date | None = Query(None, description="创建日期上限（含当天）"),
) -> Page[UserOut]:
    stmt = select(User)
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        stmt = stmt.where(or_(User.name.ilike(like), User.phone.ilike(like)))
    if position:
        stmt = stmt.where(User.position == position)
    if status:
        stmt = stmt.where(User.status == status)
    # 前端是两个原生 <input type="date">，按本机时区取整日边界（含首含尾）
    if createdFrom:
        stmt = stmt.where(User.created_at >= datetime.combine(createdFrom, time.min).astimezone())
    if createdTo:
        upper = datetime.combine(createdTo + timedelta(days=1), time.min).astimezone()
        stmt = stmt.where(User.created_at < upper)

    total = _total(db, stmt)
    offset, page_size = paginate(page, pageSize)
    rows = db.scalars(
        stmt.order_by(User.created_at.desc()).offset(offset).limit(page_size)
    ).all()
    return Page[UserOut](
        items=[UserOut.from_model(row) for row in rows],
        total=total,
        page=page,
        pageSize=page_size,
    )


@router.get("/marks", response_model=Page[MarkOut])
def list_marks(
    db: DbSession,
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    kind: Literal["all", "alert", "info"] | None = None,
    keyword: str | None = Query(None, description="匹配描述 / 创建人 / 关键点编号"),
) -> Page[MarkOut]:
    stmt = select(Mark)
    if kind and kind != "all":
        stmt = stmt.where(Mark.kind == kind)
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        # 用子查询而非 join，避免和 Mark.creator / Mark.keypoint 的 joined 加载打两次表
        stmt = stmt.where(
            or_(
                Mark.description.ilike(like),
                Mark.created_by_id.in_(select(User.id).where(User.name.ilike(like))),
                Mark.keypoint_id.in_(select(Keypoint.id).where(Keypoint.code.ilike(like))),
            )
        )

    total = _total(db, stmt)
    offset, page_size = paginate(page, pageSize)
    rows = db.scalars(
        stmt.order_by(Mark.created_at.desc()).offset(offset).limit(page_size)
    ).unique().all()
    return Page[MarkOut](
        items=[MarkOut.from_model(row) for row in rows],
        total=total,
        page=page,
        pageSize=page_size,
    )


@router.get("/audit-logs", response_model=Page[AuditLogOut])
def list_audit_logs(
    db: DbSession,
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
) -> Page[AuditLogOut]:
    stmt = select(AuditLog)
    total = _total(db, stmt)
    offset, page_size = paginate(page, pageSize)
    rows = db.scalars(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return Page[AuditLogOut](
        items=[AuditLogOut.from_model(row) for row in rows],
        total=total,
        page=page,
        pageSize=page_size,
    )


# ---------------------------------------------------------------- 账号写入（S5）

def _assert_phone_free(db: Session, phone: str, *, except_id: uuid.UUID | None = None) -> None:
    stmt = select(User.id).where(User.phone == phone)
    if except_id is not None:
        stmt = stmt.where(User.id != except_id)
    if db.scalar(stmt) is not None:
        detail = "该手机号已存在" if except_id is None else "该手机号已被占用"
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, db: DbSession, admin: AdminUser) -> UserOut:
    _assert_phone_free(db, payload.phone)

    user = User(
        name=payload.name.strip(),
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        position=payload.position,
        role=payload.role,
        status="active",
        created_by_id=admin.id,
    )
    db.add(user)
    db.flush()
    audit.record(
        db,
        actor_id=admin.id,
        action="create",
        target_type="user",
        target_id=str(user.id),
        detail=f"创建账号 {user.name}（{user.position}）",
    )
    db.commit()
    db.refresh(user)
    return UserOut.from_model(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: uuid.UUID, payload: UserUpdate, db: DbSession, admin: AdminUser
) -> UserOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    # PRD §2.3：不能停用或降级自己，防止锁死唯一管理员
    if user.id == admin.id:
        if payload.status == "disabled":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="不能停用自己的账号"
            )
        if payload.role is not None and payload.role != user.role:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="不能修改自己的角色"
            )

    if payload.phone is not None and payload.phone != user.phone:
        _assert_phone_free(db, payload.phone, except_id=user.id)
        user.phone = payload.phone
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.position is not None:
        user.position = payload.position
    if payload.role is not None:
        user.role = payload.role
    if payload.status is not None:
        user.status = payload.status

    action = "update"
    if payload.status == "disabled":
        action = "disable"
    elif payload.status == "active":
        action = "enable"
    audit.record(
        db,
        actor_id=admin.id,
        action=action,
        target_type="user",
        target_id=str(user.id),
        detail=f"更新账号 {user.name}（{user.status}）",
    )
    db.commit()
    db.refresh(user)
    return UserOut.from_model(user)


@router.post("/users/{user_id}/reset-password", response_model=PasswordOut)
def reset_password(user_id: uuid.UUID, db: DbSession, admin: AdminUser) -> PasswordOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    password = "".join(secrets.choice(PASSWORD_CHARS) for _ in range(PASSWORD_LENGTH))
    user.password_hash = hash_password(password)
    audit.record(
        db,
        actor_id=admin.id,
        action="reset_password",
        target_type="user",
        target_id=str(user.id),
        detail=f"重置 {user.name} 的密码",
    )
    db.commit()
    # 明文只在这一次响应里出现，不落库、不进审计
    return PasswordOut(password=password)
