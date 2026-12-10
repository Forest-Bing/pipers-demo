"""用户与审计的出参/入参。

约定（plan §3）：数据库列名 snake_case，出参一律 camelCase，且**绝不返回 password_hash**。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AuditLog, User

# 职位与前端 `POSITIONS` 完全一致的六项（决策 11：存中文原值，不做翻译）
Position = Literal["巡线工", "段长", "现场代表", "技术员", "监控室值班员", "司机"]
Role = Literal["admin", "user"]
Status = Literal["active", "disabled"]


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    phone: str = Field(pattern=r"^1\d{10}$")
    position: Position
    role: Role = "user"
    password: str = Field(min_length=6, max_length=72)


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    phone: str | None = Field(default=None, pattern=r"^1\d{10}$")
    position: Position | None = None
    role: Role | None = None
    status: Status | None = None


class PasswordOut(BaseModel):
    """重置密码的结果，仅此一次可见。"""

    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    phone: str
    position: str
    role: str
    status: str
    createdBy: str | None = None
    createdAt: datetime

    @classmethod
    def from_model(cls, user: User) -> "UserOut":
        return cls(
            id=str(user.id),
            name=user.name,
            phone=user.phone,
            position=user.position,
            role=user.role,
            status=user.status,
            createdBy=str(user.created_by_id) if user.created_by_id else None,
            createdAt=user.created_at,
        )


class LoginRequest(BaseModel):
    phone: str
    password: str


class LoginResponse(BaseModel):
    token: str
    user: UserOut


class AuditLogOut(BaseModel):
    id: str
    actorId: str | None = None
    actorName: str = ""
    action: str
    targetType: str
    targetId: str
    detail: str = ""
    createdAt: datetime

    @classmethod
    def from_model(cls, row: AuditLog) -> "AuditLogOut":
        return cls(
            id=str(row.id),
            actorId=str(row.actor_id) if row.actor_id else None,
            # actor 被 SET NULL 后仍要给出可读名字，前端列不出现空白
            actorName=row.actor.name if row.actor else "系统",
            action=row.action,
            targetType=row.target_type,
            targetId=row.target_id,
            detail=row.detail or "",
            createdAt=row.created_at,
        )
