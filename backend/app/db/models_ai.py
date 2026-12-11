"""AI 会话与消息表。

刻意不复用 audit_logs：那里只记业务写操作（seed 基线是 8 条），
问答属于读行为，混进去会让审计口径失真。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AiConversation(Base):
    __tablename__ = "ai_conversations"
    __table_args__ = (Index("ix_ai_conversations_user_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=func.now()
    )


class AiProposal(Base):
    """AI 账号变更单：模型只能写这张表，真正的业务写入要等管理员点确认。

    为什么单独一张表而不是塞进 ai_messages：卡片要在重开会话、换页、刷新后
    仍然显示最新状态，而消息里的 blocks 是当年的快照。状态只有一处真值，
    blocks 里的 status 在读接口里按这张表覆盖。
    """

    __tablename__ = "ai_proposals"
    __table_args__ = (
        Index("ix_ai_proposals_conversation_id", "conversation_id"),
        Index("ix_ai_proposals_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # 会话可能不存在（脚本/评估直接建提案），所以可空
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=True
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))  # user_create / user_change
    status: Mapped[str] = mapped_column(String(12), default="pending")
    summary: Mapped[str] = mapped_column(String(200), default="")
    # {"rows":[{...}], "filters":{}, "patch":{}} —— 逐条变更前/后快照
    payload: Mapped[dict] = mapped_column(JSONB)
    # 执行结果：{"counts":{}, "rows":[{...}]}；明文密码**不**落库
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AiMessage(Base):
    __tablename__ = "ai_messages"
    __table_args__ = (Index("ix_ai_messages_conversation_id", "conversation_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(12))  # user / assistant
    content: Mapped[str] = mapped_column(Text, default="")
    # 结构化渲染块：[{type: text|table|link, ...}]
    blocks: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # 本轮的工具调用明细：[{name, args, ok, ms, rows, error}]
    tool_calls: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    usage: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
