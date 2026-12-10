"""认证：只做 login + me（plan 决策 9 / D18）。没有 logout，没有改密。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.dependencies import CurrentUser, DbSession
from app.core.security import create_access_token, verify_password
from app.db.models import User
from app.schemas.user import LoginRequest, LoginResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: DbSession) -> LoginResponse:
    """三分支：成功 / 401 手机号或密码错 / 403 已停用。

    先校验凭证再看状态，避免用"账号已停用"这个文案反推出手机号是否存在。
    """
    user = db.scalar(select(User).where(User.phone == payload.phone))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="手机号或密码错误"
        )
    if user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="该账号已停用，请联系管理员"
        )

    token = create_access_token(user.id, user.role)
    return LoginResponse(token=token, user=UserOut.from_model(user))


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    """带 token 通；无 token / 过期 → 401（由 deps 统一抛出）。"""
    return UserOut.from_model(user)
