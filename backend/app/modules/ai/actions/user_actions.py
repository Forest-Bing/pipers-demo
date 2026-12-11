"""AI 账号变更：只准备变更单，由管理员确认后才落库。

为什么拆成「准备」和「执行」两道：模型对口语的映射已经出过偏差——把「类型」
理解成 role，比例就从 98.1% 算成别的口径。读错一次只是答错一句，写错一次
是几十个账号。所以写能力不挂在工具上，挂在一次人工点击上：
模型只能调 stage_*，apply_proposal 根本不进注册表，它不知道有这个操作。
"""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.models import User
from app.db.models_ai import AiProposal
from app.modules.ai import context
from app.modules.analytics.semantics import ENUMS
from app.services import analytics, audit

MAX_ITEMS = 50
TTL_MINUTES = 30

# 与 routes/admin.py 的重置密码同一套字符集：去掉易混的 0/O/1/l/I
PASSWORD_CHARS = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PASSWORD_LENGTH = 8

POSITIONS = tuple(ENUMS["position"])
ROLES = tuple(ENUMS["role"])
PHONE_RE = re.compile(r"^1\d{10}$")

UNIQUE_ADMIN_MSG = "不可执行：系统唯一管理员"
SELF_MSG = "不可执行：不能操作自己的账号"

STATUS_CN = {"active": "在册", "disabled": "停用"}


class ActionError(Exception):
    """给路由层转 HTTP 用；工具层不抛这个（工具只抛 ValueError 给模型看）。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code


# ---------------------------------------------------------------- 准备变更单


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _short(pid: uuid.UUID | str) -> str:
    return str(pid)[:6]


def _new_proposal(
    db: Session,
    *,
    kind: str,
    summary: str,
    rows: list[dict[str, Any]],
    filters: dict[str, Any] | None = None,
    patch: dict[str, Any] | None = None,
) -> AiProposal:
    ctx = context.current()
    if ctx.actor_id is None:
        raise ValueError("写操作需要管理员登录上下文，请在管理端对话里操作")

    proposal = AiProposal(
        conversation_id=ctx.conversation_id,
        actor_id=ctx.actor_id,
        kind=kind,
        status="pending",
        summary=summary[:200],
        payload={"rows": rows, "filters": filters or {}, "patch": patch or {}},
        expires_at=_now() + timedelta(minutes=TTL_MINUTES),
    )
    db.add(proposal)
    db.commit()
    db.refresh(proposal)
    return proposal


def _counts_create(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "total": len(rows),
        "create": sum(1 for r in rows if r["verdict"] == "ok"),
        "conflict": sum(1 for r in rows if r["verdict"] == "conflict"),
        "invalid": sum(1 for r in rows if r["verdict"] == "invalid"),
    }


def _counts_change(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "total": len(rows),
        "update": sum(1 for r in rows if r["verdict"] == "ok"),
        "noop": sum(1 for r in rows if r["verdict"] == "noop"),
        "blocked": sum(1 for r in rows if r["verdict"] == "blocked"),
    }


def _proposal_out(proposal: AiProposal, counts: dict[str, int]) -> dict[str, Any]:
    return {
        "proposalId": str(proposal.id),
        "kind": proposal.kind,
        "status": proposal.status,
        "summary": proposal.summary,
        "expiresAt": proposal.expires_at.isoformat(),
        "counts": counts,
        "rows": proposal.payload.get("rows") or [],
        # 前端按它决定按钮用不用警示色（停用是破坏性操作）
        "action": (proposal.payload.get("patch") or {}).get("status"),
    }


def stage_create(db: Session, users: list[dict[str, Any]] | None) -> dict[str, Any]:
    """校验一批待建账号，返回变更单（不建号）。"""
    items = [item for item in (users or []) if isinstance(item, dict)]
    if not items:
        raise ValueError("没有给出要创建的账号。需要 name（姓名）、phone（11 位手机号）、position（岗位）")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"一次最多 {MAX_ITEMS} 个账号，请分组处理")

    phones = [str(item.get("phone") or "").strip() for item in items]
    existing = set(
        db.scalars(select(User.phone).where(User.phone.in_([p for p in phones if p]))).all()
    )
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []

    for index, item in enumerate(items, start=1):
        name = str(item.get("name") or "").strip()
        phone = str(item.get("phone") or "").strip()
        position = str(item.get("position") or "").strip()
        role = str(item.get("role") or "user").strip()

        verdict, reason = "ok", ""
        if not name or len(name) > 50:
            verdict, reason = "invalid", "姓名不能为空且不超过 50 字"
        elif not PHONE_RE.match(phone):
            verdict, reason = "invalid", "手机号必须是 11 位、以 1 开头"
        elif not position:
            verdict, reason = "invalid", f"缺少岗位，可选：{'、'.join(POSITIONS)}"
        elif position not in POSITIONS:
            verdict, reason = "invalid", f"岗位不存在，可选：{'、'.join(POSITIONS)}"
        elif role not in ROLES:
            verdict, reason = "invalid", f"角色不存在，可选：{'、'.join(ROLES)}"
        elif phone in seen:
            verdict, reason = "invalid", "同一批里手机号重复"
        elif phone in existing:
            verdict, reason = "conflict", "手机号已存在"

        if phone:
            seen.add(phone)
        rows.append(
            {
                "index": index,
                "name": name,
                "phone": phone,
                "position": position,
                "role": role,
                "verdict": verdict,
                "reason": reason,
            }
        )

    counts = _counts_create(rows)
    summary = f"新建 {counts['create']} 个账号"
    if counts["conflict"]:
        summary += f"，{counts['conflict']} 个手机号已存在"
    if counts["invalid"]:
        summary += f"，{counts['invalid']} 个信息不完整"

    proposal = _new_proposal(
        db, kind="user_create", summary=summary, rows=rows, patch={"status": "active"}
    )
    return _proposal_out(proposal, counts)


def _is_last_admin(db: Session, user: User) -> bool:
    """除这名用户外还有没有在册管理员。没有 → 停用他等于把系统锁死。"""
    if user.role != "admin":
        return False
    others = db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.status == "active", User.id != user.id)
    )
    return (others or 0) == 0


def stage_change(
    db: Session,
    filters: dict[str, Any] | None,
    patch: dict[str, Any] | None,
) -> dict[str, Any]:
    """按条件圈定一批账号，算出逐条变更。不写业务表。"""
    patch = {k: v for k, v in (patch or {}).items() if v not in (None, "")}
    if not patch:
        raise ValueError("请给出要做的变更，例如 {\"status\":\"disabled\"}")
    unknown = set(patch) - {"status"}
    if unknown:
        raise ValueError(f"本期只支持停用/启用（patch.status），不支持 {', '.join(sorted(unknown))}")
    target = str(patch["status"])
    if target not in STATUS_CN:
        raise ValueError("status 只能是 disabled（停用）或 active（启用）")

    filters = {k: v for k, v in (filters or {}).items() if v not in (None, "")}
    if not filters:
        raise ValueError(
            "必须给出明确范围（position / status / role / keyword 至少一项），"
            "不允许对全表操作"
        )

    try:
        conds = analytics.build_filters("users", filters)
    except analytics.AnalyticsError as exc:
        raise ValueError(str(exc)) from exc

    total = db.scalar(select(func.count()).select_from(User).where(*conds)) or 0
    if total == 0:
        raise ValueError("没有符合条件的账号，请放宽筛选条件")
    if total > MAX_ITEMS:
        raise ValueError(f"命中 {total} 个账号，超过单次 {MAX_ITEMS} 个上限，请收窄条件")

    users = db.scalars(select(User).where(*conds).order_by(User.created_at.desc())).all()
    ctx = context.current()
    rows: list[dict[str, Any]] = []

    for index, user in enumerate(users, start=1):
        verdict, reason = "ok", ""
        if target == "disabled" and _is_last_admin(db, user):
            # 保命优先：停掉最后一个管理员，系统就再也没人能进后台。
            # 这条排在「不能操作自己」前面——单管理员场景下两条都成立，
            # 说「系统唯一管理员」更能解释为什么这件事根本做不到。
            verdict, reason = "blocked", UNIQUE_ADMIN_MSG
        elif ctx.actor_id is not None and user.id == ctx.actor_id:
            verdict, reason = "blocked", SELF_MSG
        elif target == "disabled" and user.status == "disabled":
            verdict, reason = "noop", "已是停用状态"
        elif target == "active" and user.status == "active":
            verdict, reason = "noop", "已是在册状态"

        rows.append(
            {
                "index": index,
                "userId": str(user.id),
                "name": user.name,
                "phone": user.phone,
                "position": user.position,
                "role": user.role,
                "statusBefore": user.status,
                "statusAfter": target,
                "verdict": verdict,
                "reason": reason,
            }
        )

    counts = _counts_change(rows)
    verb = "停用" if target == "disabled" else "启用"
    summary = f"{verb} {counts['update']} 个账号"
    if counts["noop"]:
        summary += f"，{counts['noop']} 个无需变更"
    if counts["blocked"]:
        summary += f"，{counts['blocked']} 个不可执行"

    proposal = _new_proposal(
        db,
        kind="user_change",
        summary=summary,
        rows=rows,
        filters=filters,
        patch={"status": target},
    )
    return _proposal_out(proposal, counts)


# ---------------------------------------------------------------- 执行 / 取消


def _load(db: Session, proposal_id: str, actor_id: uuid.UUID) -> AiProposal:
    pid = _parse_id(proposal_id)
    proposal = db.get(AiProposal, pid) if pid else None
    # 不属于当前管理员的一律按「不存在」处理，不暴露他人变更单的存在性
    if proposal is None or proposal.actor_id != actor_id:
        raise ActionError("变更单不存在", 404)
    return proposal


def _parse_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


def _claim(db: Session, proposal: AiProposal, status: str) -> None:
    """一次性状态迁移：并发点两次时只有一次 rowcount 为 1。"""
    changed = db.execute(
        update(AiProposal)
        .where(AiProposal.id == proposal.id, AiProposal.status == "pending")
        .values(status=status, applied_at=_now() if status == "applied" else None)
    ).rowcount
    db.commit()
    if not changed:
        db.refresh(proposal)
        raise ActionError(f"变更单已{_status_cn(proposal.status)}，不能重复操作", 409)


def _status_cn(status: str) -> str:
    return {"pending": "待确认", "applied": "执行", "cancelled": "取消", "expired": "过期"}.get(
        status, status
    )


def _generate_password() -> str:
    return "".join(secrets.choice(PASSWORD_CHARS) for _ in range(PASSWORD_LENGTH))


def _apply_create(db: Session, proposal: AiProposal, actor_id: uuid.UUID) -> dict[str, Any]:
    rows = proposal.payload.get("rows") or []
    results: list[dict[str, Any]] = []
    passwords: list[dict[str, str]] = []
    ok = skipped = failed = 0

    for row in rows:
        label = {"index": row.get("index"), "name": row.get("name"), "phone": row.get("phone")}
        if row.get("verdict") != "ok":
            skipped += 1
            results.append({**label, "result": "skipped", "reason": row.get("reason") or "未通过校验"})
            continue

        try:
            # 预览到确认之间可能有人抢先占了手机号，这里必须以执行时为准
            taken = db.scalar(select(User.id).where(User.phone == row["phone"]))
            if taken is not None:
                skipped += 1
                results.append({**label, "result": "skipped", "reason": "手机号已被占用"})
                continue

            password = _generate_password()
            user = User(
                name=row["name"],
                phone=row["phone"],
                password_hash=hash_password(password),
                position=row["position"],
                role=row.get("role") or "user",
                status="active",
                created_by_id=actor_id,
            )
            db.add(user)
            db.flush()
            audit.record(
                db,
                actor_id=actor_id,
                action="create",
                target_type="user",
                target_id=str(user.id),
                detail=f"AI 批量·提案 {_short(proposal.id)} 创建账号 {user.name}（{user.position}）",
            )
            db.commit()
            ok += 1
            # 明文只回给这一次响应，不落库、不进审计
            passwords.append({"name": user.name, "phone": user.phone, "password": password})
            results.append({**label, "result": "ok", "reason": ""})
        except Exception as exc:  # 单条失败不拖累整批
            db.rollback()
            failed += 1
            results.append(
                {**label, "result": "failed", "reason": f"{type(exc).__name__}: {str(exc)[:80]}"}
            )

    return {
        "counts": {"ok": ok, "skipped": skipped, "failed": failed},
        "rows": results,
        "passwords": passwords,
    }


def _apply_change(db: Session, proposal: AiProposal, actor_id: uuid.UUID) -> dict[str, Any]:
    rows = proposal.payload.get("rows") or []
    target = str((proposal.payload.get("patch") or {}).get("status") or "")
    results: list[dict[str, Any]] = []
    ok = skipped = failed = 0

    for row in rows:
        label = {"index": row.get("index"), "name": row.get("name"), "phone": row.get("phone")}
        if row.get("verdict") != "ok":
            skipped += 1
            results.append({**label, "result": "skipped", "reason": row.get("reason") or "未通过校验"})
            continue

        try:
            user = db.get(User, _parse_id(row.get("userId")))
            if user is None:
                skipped += 1
                results.append({**label, "result": "skipped", "reason": "账号已不存在"})
                continue

            # 三道复核必须按执行时的库内状态重算：预览后可能已被别人改过
            if target == "disabled" and _is_last_admin(db, user):
                skipped += 1
                results.append({**label, "result": "skipped", "reason": UNIQUE_ADMIN_MSG})
                continue
            if user.id == actor_id:
                skipped += 1
                results.append({**label, "result": "skipped", "reason": SELF_MSG})
                continue
            if user.status == target:
                skipped += 1
                results.append({**label, "result": "skipped", "reason": "状态已变更为目标值"})
                continue

            user.status = target
            audit.record(
                db,
                actor_id=actor_id,
                action="disable" if target == "disabled" else "enable",
                target_type="user",
                target_id=str(user.id),
                detail=f"AI 批量·提案 {_short(proposal.id)} {STATUS_CN.get(target, target)} {user.name}",
            )
            db.commit()
            ok += 1
            results.append({**label, "result": "ok", "reason": ""})
        except Exception as exc:
            db.rollback()
            failed += 1
            results.append(
                {**label, "result": "failed", "reason": f"{type(exc).__name__}: {str(exc)[:80]}"}
            )

    return {"counts": {"ok": ok, "skipped": skipped, "failed": failed}, "rows": results}


def apply(db: Session, proposal_id: str, actor_id: uuid.UUID) -> dict[str, Any]:
    """执行变更单。逐条独立提交：一条撞车不影响其余。"""
    proposal = _load(db, proposal_id, actor_id)

    if proposal.status == "pending" and proposal.expires_at <= _now():
        # 过期只是显示状态，不改业务数据；这里顺手把状态落定，避免卡片永远停在待确认
        db.execute(
            update(AiProposal)
            .where(AiProposal.id == proposal.id, AiProposal.status == "pending")
            .values(status="expired")
        )
        db.commit()
        raise ActionError("变更单已过期，请重新生成", 409)

    _claim(db, proposal, "applied")

    if proposal.kind == "user_create":
        outcome = _apply_create(db, proposal, actor_id)
    else:
        outcome = _apply_change(db, proposal, actor_id)

    proposal.result = {"counts": outcome["counts"], "rows": outcome["rows"]}
    db.commit()
    db.refresh(proposal)

    return {
        "proposalId": str(proposal.id),
        "status": proposal.status,
        "summary": proposal.summary,
        "counts": outcome["counts"],
        "rows": outcome["rows"],
        "passwords": outcome.get("passwords") or [],
    }


def cancel(db: Session, proposal_id: str, actor_id: uuid.UUID) -> dict[str, Any]:
    proposal = _load(db, proposal_id, actor_id)
    _claim(db, proposal, "cancelled")
    return {"proposalId": str(proposal.id), "status": "cancelled"}


def get(db: Session, proposal_id: str, actor_id: uuid.UUID) -> dict[str, Any]:
    proposal = _load(db, proposal_id, actor_id)
    status = proposal.status
    # 过期不写库也能算：到期后第一次打开就该显示过期
    if status == "pending" and proposal.expires_at <= _now():
        status = "expired"
    return {
        "proposalId": str(proposal.id),
        "kind": proposal.kind,
        "status": status,
        "summary": proposal.summary,
        "expiresAt": proposal.expires_at.isoformat(),
        "counts": (proposal.result or {}).get("counts") or _counts_of(proposal),
        "rows": proposal.payload.get("rows") or [],
        "result": proposal.result,
    }


def _counts_of(proposal: AiProposal) -> dict[str, int]:
    rows = proposal.payload.get("rows") or []
    return _counts_create(rows) if proposal.kind == "user_create" else _counts_change(rows)


def hydrate(db: Session, blocks: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """把历史消息里 action 块的旧状态，按提案表的最新状态覆盖。

    不做这件事的话，昨天确认过的卡片今天打开还是「待确认」，点下去报 409。
    """
    if not blocks:
        return blocks

    ids = [
        block.get("proposalId")
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "action" and block.get("proposalId")
    ]
    parsed = [pid for pid in (_parse_id(i) for i in ids) if pid]
    if not parsed:
        return blocks

    rows = db.scalars(select(AiProposal).where(AiProposal.id.in_(parsed))).all()
    latest = {str(row.id): row for row in rows}

    out: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "action":
            out.append(block)
            continue
        proposal = latest.get(str(block.get("proposalId") or ""))
        if proposal is None:
            out.append(block)
            continue
        status = proposal.status
        if status == "pending" and proposal.expires_at <= _now():
            status = "expired"
        out.append(
            {
                **block,
                "status": status,
                "summary": proposal.summary or block.get("summary"),
                "counts": (proposal.result or {}).get("counts") or block.get("counts"),
                "result": proposal.result,
            }
        )
    return out
