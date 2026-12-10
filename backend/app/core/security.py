"""bcrypt 直调 + JWT HS256（plan 决策 7/8：不装 passlib，不做 refresh）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.core.config import settings

ALGORITHM = "HS256"

# bcrypt 5.x 对 >72 字节的密码直接抛 ValueError，这里先截断语义上更安全
_BCRYPT_MAX_BYTES = 72


def hash_password(password: str) -> str:
    raw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=10)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """校验失败一律返回 False，不向路由层泄漏 bcrypt 的异常类型。"""
    try:
        raw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(subject: str | uuid.UUID, role: str) -> str:
    """payload 只有 sub/role/exp（外加 iat），不塞权限清单。"""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(subject),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    """验签 + 过期校验；失败抛 jwt.PyJWTError，由 deps 转成 401。"""
    return jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
