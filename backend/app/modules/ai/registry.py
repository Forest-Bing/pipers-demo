"""AI 工具注册表。

每个工具 = 名字 + 给模型看的描述 + JSON Schema + 执行函数。
执行函数签名统一为 (db, args) -> dict，且必须自行把预期错误转成可读消息，
让模型能带着错误信息重试，而不是让整个请求 500。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[Session, dict[str, Any]], dict[str, Any]]
    read_only: bool = True
    scope: str = "admin"


REGISTRY: dict[str, ToolSpec] = {}


def register(
    *,
    name: str,
    description: str,
    parameters: dict[str, Any],
    read_only: bool = True,
    scope: str = "admin",
) -> Callable[[Callable[[Session, dict[str, Any]], dict[str, Any]]], Callable]:
    def deco(fn: Callable[[Session, dict[str, Any]], dict[str, Any]]):
        REGISTRY[name] = ToolSpec(
            name=name,
            description=description,
            parameters=parameters,
            handler=fn,
            read_only=read_only,
            scope=scope,
        )
        return fn

    return deco


def openai_tools(scope: str = "admin") -> list[dict[str, Any]]:
    """转成 OpenAI 兼容的 function 定义。"""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in REGISTRY.values()
        if t.scope == scope
    ]


def call_tool(db: Session, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """执行工具并统一包装结果。异常不外抛，转成 {ok: false, error}。

    注意每次都 rollback：工具里的 SQL 一旦报错，PostgreSQL 会把整个事务置为
    aborted，后续任何语句都返回 InFailedSqlTransaction。这里把错误吞掉继续跑，
    但会话还留在坏事务里——后面写 assistant 消息时会 500（真踩过）。
    """
    spec = REGISTRY.get(name)
    if spec is None:
        return {"ok": False, "error": f"未知工具 {name}，可用：{', '.join(REGISTRY)}"}

    started = time.perf_counter()
    try:
        data = spec.handler(db, args or {})
        return {
            "ok": True,
            "data": data,
            "ms": int((time.perf_counter() - started) * 1000),
        }
    except (ValueError, TypeError) as exc:
        # 语义层校验错误：把合法取值一并回给模型，便于它改参重试
        db.rollback()
        return {
            "ok": False,
            "error": str(exc),
            "ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:  # pragma: no cover - 兜底，避免 500
        db.rollback()
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            "ms": int((time.perf_counter() - started) * 1000),
        }


def load_builtin_tools() -> None:
    """导入即注册。供 agent 启动时调用一次。"""
    from app.modules.ai.tools import analytics_tools, sql_tool, write_tools  # noqa: F401
