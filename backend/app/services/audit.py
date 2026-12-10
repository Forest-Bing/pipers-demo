"""写审计的唯一入口（plan §2 services/audit.py）。

所有业务写操作都从这里落 `audit_logs`；detail 是 varchar(500) 的中文摘要，不存 diff 快照（M4）。
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.db.models import AuditLog

MAX_DETAIL = 500


def record(
    db: Session,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    target_type: str,
    target_id: str,
    detail: str,
) -> AuditLog:
    """只 add 不 commit，由调用方和业务写入放进同一个事务。"""
    row = AuditLog(
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id)[:50],
        detail=(detail or "")[:MAX_DETAIL],
    )
    db.add(row)
    return row
