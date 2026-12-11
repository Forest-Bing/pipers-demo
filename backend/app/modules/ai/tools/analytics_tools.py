"""三个查询原语：能力发现、聚合、明细检索。

刻意不做「一个问题一个工具」——由 指标 × 维度 × 过滤 × 时间粒度 组合出问法，
新增指标只需在语义层加一条配置，这里零改动。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.modules.ai.registry import register
from app.modules.analytics.semantics import (
    DIMENSIONS_BY_ENTITY,
    ENTITIES,
    METRICS,
)
from app.services import analytics

ENTITY_ENUM = list(ENTITIES)
METRIC_ENUM = list(METRICS)
DIMENSION_ENUM = sorted({d.name for d in DIMENSIONS_BY_ENTITY.values()})


@register(
    name="describe_data",
    description=(
        "了解本系统有哪些可查数据：实体、指标（含口径）、维度、过滤项与枚举取值。"
        "不确定该用哪个指标或维度名时，先调它；参数 entity 留空返回全部。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "entity": {
                "type": "string",
                "enum": ENTITY_ENUM,
                "description": "只查看某个实体，留空则返回全部",
            }
        },
        "required": [],
        "additionalProperties": False,
    },
)
def describe_data(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    return analytics.describe(args.get("entity"))


@register(
    name="aggregate",
    description=(
        "按「指标 × 维度 × 过滤 × 时间粒度」聚合，用于计数、占比、分布、排名、趋势、交叉对比。\n"
        "规则：① 指标必须属于所选 entity；② 占比由服务自动计算并返回 <指标>_pct，不要自己算百分比；"
        "③ 传 time_grain 得到按时间分组的序列（默认按时间正序）；④ 不传 dimensions 时返回单行总计。\n"
        "示例：各职位人数 → entity=users, metrics=[user_count], dimensions=[position]；"
        "近半年每月新增 → entity=users, metrics=[user_count], time_grain=month。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "entity": {"type": "string", "enum": ENTITY_ENUM},
            "metrics": {
                "type": "array",
                "items": {"type": "string", "enum": METRIC_ENUM},
                "minItems": 1,
                "maxItems": 6,
                "description": "要计算的指标名，可多个",
            },
            "dimensions": {
                "type": "array",
                "items": {"type": "string", "enum": DIMENSION_ENUM},
                "maxItems": 3,
                "description": "分组维度；留空表示只要总计",
            },
            "filters": {
                "type": "object",
                "description": "过滤条件，键必须是该 entity 支持的过滤项",
                "additionalProperties": True,
            },
            "time_grain": {
                "type": "string",
                "enum": ["day", "week", "month", "quarter", "year"],
                "description": "时间粒度，给了就按时间分组",
            },
            "order": {
                "type": "string",
                "enum": ["value_desc", "value_asc", "key_asc"],
                "description": "默认：有时间粒度按时间正序，否则按第一个指标降序",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
        },
        "required": ["entity", "metrics"],
        "additionalProperties": False,
    },
)
def aggregate_tool(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    return analytics.aggregate(
        db,
        entity=str(args["entity"]),
        metrics=[str(m) for m in args["metrics"]],
        dimensions=[str(d) for d in (args.get("dimensions") or [])],
        filters=args.get("filters") or {},
        time_grain=args.get("time_grain"),
        order=args.get("order"),
        limit=int(args.get("limit") or 20),
    )


@register(
    name="find_records",
    description=(
        "按条件列出明细记录（谁、哪些、具体是谁）。手机号默认脱敏。\n"
        "用于「停用的用户都是谁」「段长有哪几个人」这类需要具体名单的问题；"
        "只要数字（多少人）请用 aggregate。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "entity": {"type": "string", "enum": ENTITY_ENUM},
            "filters": {
                "type": "object",
                "description": "过滤条件，键必须是该 entity 支持的过滤项",
                "additionalProperties": True,
            },
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 6,
                "description": "要返回的字段名；留空取默认前 6 个",
            },
            "order": {
                "type": "string",
                "description": "排序字段，前缀 - 表示倒序，如 -createdAt",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
        },
        "required": ["entity"],
        "additionalProperties": False,
    },
)
def find_records_tool(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    return analytics.find_records(
        db,
        entity=str(args["entity"]),
        filters=args.get("filters") or {},
        fields=[str(f) for f in args["fields"]] if args.get("fields") else None,
        order=str(args.get("order") or "-createdAt"),
        limit=int(args.get("limit") or 10),
    )
