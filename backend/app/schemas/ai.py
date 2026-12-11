"""AI 问答的出参/入参。约定同其他模块：出参 camelCase。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500, description="用户提问")
    conversationId: str | None = Field(
        default=None, description="续问时带上上一轮返回的会话 id；留空则新开会话"
    )


class ChatResponse(BaseModel):
    conversationId: str
    answer: str
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    toolCalls: list[dict[str, Any]] = Field(default_factory=list)
    usage: dict[str, int] = Field(default_factory=dict)
    rounds: int = 0
    error: str | None = None
    latencyMs: int = 0
    provider: str = "unknown"
    model: str = "unknown"


class AiStatusOut(BaseModel):
    provider: str
    model: str
    keyConfigured: bool
    tools: list[str]
    maxRounds: int
    maxTokens: int
    sqlRowCap: int
    sqlTimeoutMs: int


class ConversationOut(BaseModel):
    id: str
    title: str
    createdAt: str
    updatedAt: str | None = None


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    blocks: list[dict[str, Any]] | None = None
    toolCalls: list[dict[str, Any]] | None = None
    usage: dict[str, Any] | None = None
    latencyMs: int | None = None
    error: str | None = None
    createdAt: str


class ProposalOut(BaseModel):
    """账号变更单。status 只有 pending / applied / cancelled / expired 四种。"""

    proposalId: str
    kind: str
    status: str
    summary: str
    expiresAt: str
    counts: dict[str, int] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    result: dict[str, Any] | None = None


class ProposalApplyOut(BaseModel):
    proposalId: str
    status: str
    summary: str
    counts: dict[str, int] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    # 新建账号的初始密码，只在这唯一一次响应里出现，不落库
    passwords: list[dict[str, str]] = Field(default_factory=list)


class ProposalCancelOut(BaseModel):
    proposalId: str
    status: str
