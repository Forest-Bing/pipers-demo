"""Agent 循环：一次提问 → 多轮工具调用 → 结构化回答。

同一条生成器同时服务两种入口：
  /api/ai/chat         —— 收完所有事件，一次性返回 JSON
  /api/ai/chat/stream  —— 边生成边转 SSE

事件协议（前端按 type 分派）：
  meta          会话与模型信息，第一帧必发
  round         第 n 轮开始
  delta         回答文本增量
  reset_text    本轮其实是工具轮，前面吐的字作废（前端清空当前气泡）
  tool          开始执行某工具
  tool_result   工具执行完毕（含耗时、行数、可选错误）
  block         结构化渲染块
  done          结束：完整答案 + 块 + 用量
  error         失败：给人看的一句话
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.ai import context, prompts
from app.modules.ai.blocks import build_blocks
from app.modules.ai.provider import LLMError, Provider, ToolCall, get_provider
from app.modules.ai.registry import REGISTRY, call_tool, load_builtin_tools, openai_tools


@dataclass
class ToolTrace:
    name: str
    args: dict[str, Any]
    ok: bool
    ms: int = 0
    rowCount: int = 0
    truncated: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "args": self.args,
            "ok": self.ok,
            "ms": self.ms,
            "rowCount": self.rowCount,
            "truncated": self.truncated,
            "error": self.error,
        }


@dataclass
class AgentOutcome:
    answer: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    toolCalls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    rounds: int = 0
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _add_usage(total: dict[str, int], part: dict[str, int]) -> None:
    for key in ("promptTokens", "completionTokens", "totalTokens"):
        total[key] = total.get(key, 0) + int(part.get(key) or 0)


def _parse_args(call: ToolCall) -> tuple[dict[str, Any], str | None]:
    raw = (call.arguments or "").strip()
    if not raw:
        return {}, None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, f"参数不是合法 JSON（{exc.msg}），请只输出一个 JSON 对象"
    if not isinstance(value, dict):
        return {}, "参数必须是 JSON 对象，例如 {\"entity\":\"users\"}"
    return value, None


def run(
    db: Session,
    *,
    question: str,
    history: list[dict[str, str]] | None = None,
    provider: Provider | None = None,
    actor_id: Any = None,
    conversation_id: Any = None,
) -> Iterator[dict[str, Any]]:
    llm = provider or get_provider()
    load_builtin_tools()  # 幂等；保证脚本/测试直接调 agent 时注册表也是满的
    messages = prompts.build_messages(question=question, history=history)
    tools = openai_tools()

    started = time.perf_counter()
    outcome = AgentOutcome()
    outcome.meta = {
        "provider": getattr(llm, "name", "unknown"),
        "model": getattr(llm, "model", "unknown"),
        "maxRounds": settings.llm_max_rounds,
        "tools": sorted(t["function"]["name"] for t in tools),
    }

    yield {"type": "meta", "conversationReady": True, "meta": outcome.meta}

    max_rounds = max(1, settings.llm_max_rounds)
    final_text = ""

    try:
        for round_index in range(1, max_rounds + 1):
            outcome.rounds = round_index
            yield {"type": "round", "index": round_index}

            # 最后一轮不再给工具，逼模型用已有结果作答，避免「只调用不回答」
            use_tools = tools if round_index < max_rounds else []
            if not use_tools and round_index == max_rounds and outcome.toolCalls:
                messages.append(
                    {
                        "role": "user",
                        "content": "已达到查询轮次上限。请只根据上面已经拿到的数据作答，不要再调用工具。",
                    }
                )

            round_text = ""
            calls: list[ToolCall] = []
            for event in llm.stream(messages, use_tools):
                kind = event.get("type")
                if kind == "text":
                    round_text += event.get("text") or ""
                    yield {"type": "delta", "text": event.get("text") or ""}
                elif kind == "usage":
                    _add_usage(outcome.usage, event.get("usage") or {})
                elif kind == "tool_calls":
                    calls = list(event.get("calls") or [])

            if not calls:
                final_text = round_text.strip()
                break

            # 模型先说话再调工具：刚才的增量作废，由下一轮重新生成
            if round_text.strip():
                yield {"type": "reset_text"}
            messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": c.arguments or "{}"},
                        }
                        for c in calls
                    ],
                }
            )

            for call in calls:
                args, arg_error = _parse_args(call)
                yield {"type": "tool", "id": call.id, "name": call.name, "args": args}

                if arg_error:
                    result = {"ok": False, "error": arg_error, "ms": 0}
                else:
                    # 上下文只在这一次调用内有效，不能包住整条生成器：
                    # SSE 生成器被 StreamingResponse 用线程池逐帧续跑，每次 next()
                    # 可能落到不同线程，而 ContextVar 是线程局部的。整段包住的话
                    # 一是工具里读不到 actor，二是跨线程 reset 直接抛 ValueError。
                    with context.scope(
                        actor_id=actor_id, conversation_id=conversation_id
                    ):
                        result = call_tool(db, call.name, args)

                payload = result.get("data") or {}
                # 写工具只返回 rows（没有 row_count），不补这一下轨迹里会显示「0 行」
                row_count = payload.get("row_count")
                if row_count is None and isinstance(payload.get("rows"), list):
                    row_count = len(payload["rows"])

                trace = ToolTrace(
                    name=call.name,
                    args=args,
                    ok=bool(result.get("ok")),
                    ms=int(result.get("ms") or 0),
                    rowCount=int(row_count or 0),
                    truncated=bool((payload.get("meta") or {}).get("truncated")),
                    error=result.get("error"),
                )
                outcome.toolCalls.append(trace.as_dict())
                yield {
                    "type": "tool_result",
                    "id": call.id,
                    "name": call.name,
                    "ok": trace.ok,
                    "ms": trace.ms,
                    "rowCount": trace.rowCount,
                    "truncated": trace.truncated,
                    "error": trace.error,
                }

                if trace.ok:
                    for block in build_blocks(
                        tool_name=call.name, args=args, result=result
                    ):
                        outcome.blocks.append(block)
                        yield {"type": "block", "block": block}

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": prompts.tool_message_content(result),
                    }
                )
        else:
            # 轮次用尽仍在调工具：不编造，如实说明
            outcome.error = "查询轮次已用完，还没能得出确定结论"
            yield {"type": "error", "message": outcome.error}

    except LLMError as exc:
        outcome.error = str(exc)
        yield {"type": "error", "message": str(exc)}
    except Exception as exc:  # 兜底：不把堆栈甩给前端
        outcome.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        yield {"type": "error", "message": "查询过程中出错了，请稍后重试"}

    if not final_text and not outcome.error:
        if outcome.toolCalls:
            ok = [t for t in outcome.toolCalls if t["ok"]]
            final_text = (
                f"已完成 {len(outcome.toolCalls)} 次查询（成功 {len(ok)} 次），"
                "但未能生成结论，请换个问法再试。"
            )
        else:
            final_text = "这个问题我没能给出结论，可以换个问法，或让我先列出可查的数据范围。"

    outcome.answer = final_text
    outcome.meta["latencyMs"] = int((time.perf_counter() - started) * 1000)

    yield {
        "type": "done",
        "answer": outcome.answer,
        "blocks": outcome.blocks,
        "toolCalls": outcome.toolCalls,
        "usage": outcome.usage,
        "rounds": outcome.rounds,
        "error": outcome.error,
        "meta": outcome.meta,
    }


def collect(
    db: Session,
    *,
    question: str,
    history: list[dict[str, str]] | None = None,
    actor_id: Any = None,
    conversation_id: Any = None,
) -> AgentOutcome:
    """非流式入口：把事件流收成一个结果。"""
    outcome = AgentOutcome()
    for event in run(
        db,
        question=question,
        history=history,
        actor_id=actor_id,
        conversation_id=conversation_id,
    ):
        if event["type"] == "done":
            outcome = AgentOutcome(
                answer=event["answer"],
                blocks=event["blocks"],
                toolCalls=event["toolCalls"],
                usage=event["usage"],
                rounds=event["rounds"],
                error=event["error"],
                meta=event["meta"],
            )
        elif event["type"] == "error":
            outcome.error = event["message"]
    if not outcome.answer:
        outcome.answer = "查询失败，请稍后重试。"

    # 兜底提示：避免前端拿到空表格又不知道为什么
    if not outcome.toolCalls and not outcome.error and outcome.answer:
        outcome.meta["noTools"] = True
    if outcome.toolCalls:
        outcome.meta["toolsUsed"] = sorted({t["name"] for t in outcome.toolCalls})
    outcome.meta["registeredTools"] = sorted(REGISTRY)
    return outcome
