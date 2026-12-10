"""鉴权依赖：get_current_user / require_admin。

只做 Bearer 解析，不做 cookie、不做 session；错误体保持 FastAPI 默认 {"detail": "..."}。
"""

from __future__ import annotations

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.db.models import User
from app.db.session import get_db

# auto_error=False：缺 token 时自己决定文案与状态码，避免 FastAPI 默认的 "Not authenticated"
bearer_scheme = HTTPBearer(auto_error=False, description="登录后拿到的 JWT")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or not credentials.credentials:
        raise _unauthorized("未登录，请先登录")

    try:
        payload = decode_token(credentials.credentials)
    except jwt.PyJWTError:
        raise _unauthorized("登录状态已失效，请重新登录") from None

    subject = payload.get("sub")
    if not subject:
        raise _unauthorized("登录状态已失效，请重新登录")

    try:
        user_id = uuid.UUID(subject)
    except ValueError:
        raise _unauthorized("登录状态已失效，请重新登录") from None

    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized("登录状态已失效，请重新登录")
    # token 有效但账号已被停用：403，前端按"请联系管理员"处理
    if user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="该账号已停用，请联系管理员"
        )
    return user


def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return user


DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
