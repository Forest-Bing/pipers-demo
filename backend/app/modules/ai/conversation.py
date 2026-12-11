"""会话落库。

为什么落库而不是无状态：管理员会连着追问（「那停用的呢」「只看本月」），
没有上下文就只能每句都重问一遍条件；同时落库也留下了「AI 到底查了什么」的痕迹，
出问题能复盘是哪次工具调用给了错数。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models_ai import AiConversation, AiMessage

MAX_HISTORY_TURNS = 6  # 追问上下文只带最近 6 条，多了挤占工具结果的 token 预算


def parse_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


def ensure_conversation(
    db: Session, *, user_id: uuid.UUID, conversation_id: str | None, question: str
) -> AiConversation:
    """有 id 且属于当前用户就复用，否则新开一个（前端拿到的 id 永远是有效的）。"""
    cid = parse_id(conversation_id)
    if cid is not None:
        found = db.scalar(
            select(AiConversation).where(
                AiConversation.id == cid, AiConversation.user_id == user_id
            )
        )
        if found is not None:
            return found

    conv = AiConversation(user_id=user_id, title=question.strip()[:60] or "新的对话")
    db.add(conv)
    db.flush()
    return conv


def history_for(db: Session, conversation_id: uuid.UUID) -> list[dict[str, str]]:
    rows = db.scalars(
        select(AiMessage)
        .where(AiMessage.conversation_id == conversation_id)
        .order_by(AiMessage.id.desc())
        .limit(MAX_HISTORY_TURNS)
    ).all()
    return [
        {"role": message.role, "content": message.content or ""}
        for message in reversed(rows)
        if message.role in ("user", "assistant") and (message.content or "").strip()
    ]


def append_question(db: Session, *, conversation_id: uuid.UUID, question: str) -> None:
    """提问先落库。

    为什么要拆开：流式回答中途被用户「停止生成」或关页面时，生成器不会走到收尾，
    整轮一起写就会留下「有会话、零消息」的空壳（真实踩过，列表里一堆空对话）。
    先写问题，中断后至少这轮问的是什么还在，而且不会出现孤儿会话。
    """
    db.add(
        AiMessage(conversation_id=conversation_id, role="user", content=question.strip())
    )
    conv = db.get(AiConversation, conversation_id)
    if conv is not None:
        if not conv.title:
            conv.title = question.strip()[:60]
        conv.updated_at = datetime.now(timezone.utc)
    db.commit()


def append_answer(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    answer: str,
    blocks: list[dict[str, Any]] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, int] | None = None,
    latency_ms: int | None = None,
    error: str | None = None,
) -> None:
    """回答收尾落库。问题已由 append_question 写过，这里只补 assistant 侧。"""
    # 失败的轮次也记，但要带上 error，便于区分「答错了」和「没问过」
    db.add(
        AiMessage(
            conversation_id=conversation_id,
            role="assistant",
            content=answer or "",
            blocks=blocks or None,
            tool_calls=tool_calls or None,
            usage=usage or None,
            latency_ms=latency_ms,
            error=(error or "")[:300] or None,
        )
    )
    conv = db.get(AiConversation, conversation_id)
    if conv is not None:
        # 显式写一次时间：onupdate 只在「有列被真的改动」时才触发，
        # 标题已经存在的情况下上面的赋值不算改动，会话会被排到列表末尾。
        conv.updated_at = datetime.now(timezone.utc)
    db.commit()


def list_conversations(db: Session, *, user_id: uuid.UUID, limit: int = 20) -> list[AiConversation]:
    return list(
        db.scalars(
            select(AiConversation)
            .where(AiConversation.user_id == user_id)
            .order_by(AiConversation.updated_at.desc().nullslast(), AiConversation.created_at.desc())
            .limit(limit)
        ).all()
    )


def messages_of(
    db: Session, *, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> list[AiMessage] | None:
    conv = db.scalar(
        select(AiConversation).where(
            AiConversation.id == conversation_id, AiConversation.user_id == user_id
        )
    )
    if conv is None:
        return None
    return list(
        db.scalars(
            select(AiMessage)
            .where(AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.id.asc())
        ).all()
    )
