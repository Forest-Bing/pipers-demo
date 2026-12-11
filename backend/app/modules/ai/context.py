"""工具执行上下文（谁在问、在哪个会话里问）。

为什么用 ContextVar 而不是改 handler 签名：读工具对一个已登录的管理员来说
不需要知道是谁在问，硬塞一个参数会让 4 个既有工具全部改签名、评估脚本
也要跟着改。写工具才需要归属，按需取即可。

作用域只覆盖一次 agent.run，退出即复位，不会串到同一线程的其它请求。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class ToolContext:
    actor_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


_CTX: ContextVar[ToolContext] = ContextVar("ai_tool_context", default=ToolContext())


def current() -> ToolContext:
    return _CTX.get()


@contextmanager
def scope(
    *, actor_id: uuid.UUID | None, conversation_id: uuid.UUID | None
) -> Iterator[ToolContext]:
    token = _CTX.set(ToolContext(actor_id=actor_id, conversation_id=conversation_id))
    try:
        yield _CTX.get()
    finally:
        # 生成器中途被关闭（用户点停止）也会走到这里
        _CTX.reset(token)
