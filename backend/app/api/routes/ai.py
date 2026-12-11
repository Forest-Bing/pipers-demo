"""管理端 AI 问答接口。

只对管理员开放：能查全库用户与审计日志的对话窗，不该出现在普通用户界面上。
两个入口共用同一个 agent 生成器，非流式只是为了方便脚本与评估集调用。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.dependencies import AdminUser, DbSession, require_admin
from app.core.config import settings
from app.db.session import SessionLocal
from app.modules.ai import agent, conversation
from app.modules.ai.actions import user_actions
from app.modules.ai.provider import get_provider
from app.modules.ai.registry import REGISTRY, load_builtin_tools
from app.schemas.ai import (
    AiStatusOut,
    ChatRequest,
    ChatResponse,
    ConversationOut,
    MessageOut,
    ProposalApplyOut,
    ProposalCancelOut,
    ProposalOut,
)

log = logging.getLogger("pipe.ai")

router = APIRouter(
    prefix="/ai", tags=["ai"], dependencies=[Depends(require_admin)]
)

# 导入即注册工具；只依赖 registry 的脚本也会自己调一次，重复调用无副作用
load_builtin_tools()


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@router.get("/status", response_model=AiStatusOut)
def ai_status() -> AiStatusOut:
    """前端用来判断该不该显示 AI 入口（没配 Key 也能用，走本地 mock）。"""
    llm = get_provider()
    return AiStatusOut(
        provider=getattr(llm, "name", "unknown"),
        model=getattr(llm, "model", "unknown"),
        keyConfigured=bool(settings.llm_api_key.strip()),
        tools=sorted(REGISTRY),
        maxRounds=settings.llm_max_rounds,
        maxTokens=settings.llm_max_tokens,
        sqlRowCap=settings.ai_sql_row_cap,
        sqlTimeoutMs=settings.ai_sql_timeout_ms,
    )


@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, db: DbSession, user: AdminUser) -> ChatResponse:
    question = payload.message.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="问题不能为空")

    conv = conversation.ensure_conversation(
        db, user_id=user.id, conversation_id=payload.conversationId, question=question
    )
    conversation.append_question(db, conversation_id=conv.id, question=question)

    history = conversation.history_for(db, conv.id)
    outcome = agent.collect(
        db,
        question=question,
        history=history,
        actor_id=user.id,
        conversation_id=conv.id,
    )

    conversation.append_answer(
        db,
        conversation_id=conv.id,
        answer=outcome.answer,
        blocks=outcome.blocks,
        tool_calls=outcome.toolCalls,
        usage=outcome.usage,
        latency_ms=outcome.meta.get("latencyMs"),
        error=outcome.error,
    )

    return ChatResponse(
        conversationId=str(conv.id),
        answer=outcome.answer,
        blocks=outcome.blocks,
        toolCalls=outcome.toolCalls,
        usage=outcome.usage,
        rounds=outcome.rounds,
        error=outcome.error,
        latencyMs=int(outcome.meta.get("latencyMs") or 0),
        provider=str(outcome.meta.get("provider") or "unknown"),
        model=str(outcome.meta.get("model") or "unknown"),
    )


@router.post("/chat/stream")
def chat_stream(payload: ChatRequest, user: AdminUser) -> StreamingResponse:
    """SSE。事件体见 agent 模块头部注释。

    StreamingResponse 会跨出请求作用域，所以这里自己开 session：
    依赖注入的 session 在响应开始后就会被回收，用它写库会拿到已关闭的连接。
    """
    question = payload.message.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="问题不能为空")

    user_id = user.id
    conversation_id = payload.conversationId

    conv_id_for_log = conversation_id or "new"

    def events() -> Iterator[str]:
        nonlocal conv_id_for_log
        db: Session = SessionLocal()
        try:
            conv = conversation.ensure_conversation(
                db, user_id=user_id, conversation_id=conversation_id, question=question
            )
            # 问题先落库：用户点「停止生成」或关页面时不会走收尾，
            # 整轮一起写会留下零消息的空会话
            conversation.append_question(db, conversation_id=conv.id, question=question)
            conv_id_for_log = str(conv.id)
            yield _sse({"type": "conversation", "conversationId": str(conv.id)})

            history = conversation.history_for(db, conv.id)
            for event in agent.run(
                db,
                question=question,
                history=history,
                actor_id=user_id,
                conversation_id=conv.id,
            ):
                if event["type"] == "done":
                    conversation.append_answer(
                        db,
                        conversation_id=conv.id,
                        answer=event["answer"],
                        blocks=event["blocks"],
                        tool_calls=event["toolCalls"],
                        usage=event["usage"],
                        latency_ms=event["meta"].get("latencyMs"),
                        error=event["error"],
                    )
                yield _sse(event)
        except GeneratorExit:
            # 客户端断开：问题已落库，这轮不补 assistant，如实留个记录即可。
            # 这里不能 yield（生成器正在关闭），只能记日志后继续抛。
            log.info("ai stream cancelled by client, conversation=%s", conv_id_for_log)
            raise
        except Exception as exc:  # 已经吐出 200 头了，只能靠事件体报错
            log.exception("ai stream failed")
            yield _sse({"type": "error", "message": f"服务端异常：{type(exc).__name__}"})
        finally:
            db.close()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            # 关掉 nginx 一类反代的缓冲，否则流式会攒成一坨
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(db: DbSession, user: AdminUser) -> list[ConversationOut]:
    rows = conversation.list_conversations(db, user_id=user.id)
    return [
        ConversationOut(
            id=str(c.id),
            title=c.title or "",
            createdAt=c.created_at.isoformat() if c.created_at else "",
            updatedAt=c.updated_at.isoformat() if c.updated_at else None,
        )
        for c in rows
    ]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: str, db: DbSession, user: AdminUser
) -> list[MessageOut]:
    cid = conversation.parse_id(conversation_id)
    if cid is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="会话 id 不合法")

    rows = conversation.messages_of(db, user_id=user.id, conversation_id=cid)
    if rows is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    return [
        MessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            # action 块在库里是生成当刻的快照，这里按提案表补最新状态，
            # 否则确认过的卡片重开会话还显示「待确认」
            blocks=user_actions.hydrate(db, m.blocks),
            toolCalls=m.tool_calls,
            usage=m.usage,
            latencyMs=m.latency_ms,
            error=m.error,
            createdAt=m.created_at.isoformat() if m.created_at else "",
        )
        for m in rows
    ]


# ---------------------------------------------------------------- 变更单
#
# 这里是全系统唯一能让 AI 相关流程改业务数据的地方，而且必须是人点出来的。
# 模型侧不存在 apply 工具：它能生成变更单，但没有能力执行。


def _proposal_error(exc: user_actions.ActionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
def get_proposal(proposal_id: str, db: DbSession, user: AdminUser) -> ProposalOut:
    try:
        data = user_actions.get(db, proposal_id, user.id)
    except user_actions.ActionError as exc:
        raise _proposal_error(exc) from exc
    return ProposalOut(**data)


@router.post("/proposals/{proposal_id}/apply", response_model=ProposalApplyOut)
def apply_proposal(proposal_id: str, db: DbSession, user: AdminUser) -> ProposalApplyOut:
    """执行变更单。一次性：重复点击返回 409，不会执行两遍。"""
    try:
        data = user_actions.apply(db, proposal_id, user.id)
    except user_actions.ActionError as exc:
        raise _proposal_error(exc) from exc
    return ProposalApplyOut(**data)


@router.post("/proposals/{proposal_id}/cancel", response_model=ProposalCancelOut)
def cancel_proposal(proposal_id: str, db: DbSession, user: AdminUser) -> ProposalCancelOut:
    try:
        data = user_actions.cancel(db, proposal_id, user.id)
    except user_actions.ActionError as exc:
        raise _proposal_error(exc) from exc
    return ProposalCancelOut(**data)
