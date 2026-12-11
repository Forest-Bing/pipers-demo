"""聚合与检索的执行面。

页面（admin 路由）和 AI 工具都调这里，保证两边口径一致。
所有入参先经语义层校验：未知实体/指标/维度/过滤项都会被拒，并返回合法取值。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Attachment, AuditLog, Keypoint, Mark, Pipeline, User
from app.modules.analytics.semantics import (
    DIMENSIONS_BY_ENTITY,
    ENTITIES,
    ENUMS,
    METRICS,
    DimensionSpec,
    EntitySpec,
    FilterSpec,
    MetricSpec,
)

MAX_AGG_ROWS = 200
MAX_FIND_ROWS = 20

TIME_GRAINS = {"day": "YYYY-MM-DD", "week": 'IYYY-"W"IW', "month": "YYYY-MM", "quarter": 'YYYY-"Q"Q', "year": "YYYY"}

# 需要跨表时的 join 定义：(基准实体, 关联实体) -> (目标模型, on 条件)
JOIN_SPECS: dict[tuple[str, str], tuple[Any, Any]] = {
    ("users", "marks"): (Mark, Mark.created_by_id == User.id),
    ("marks", "users"): (User, User.id == Mark.created_by_id),
    ("marks", "keypoints"): (Keypoint, Keypoint.id == Mark.keypoint_id),
    ("marks", "attachments"): (Attachment, Attachment.mark_id == Mark.id),
    ("keypoints", "pipelines"): (Pipeline, Pipeline.id == Keypoint.pipeline_id),
}


class AnalyticsError(ValueError):
    """语义层校验失败。调用方负责翻译成 422 或工具错误。"""


# ---------------------------------------------------------------- 校验


def _entity(name: str) -> EntitySpec:
    spec = ENTITIES.get(name)
    if spec is None:
        raise AnalyticsError(
            f"未知实体 {name!r}，可用：{', '.join(ENTITIES)}"
        )
    return spec


def _metric(entity: str, name: str) -> MetricSpec:
    spec = METRICS.get(name)
    if spec is None:
        valid = [m.name for m in METRICS.values() if m.entity == entity]
        raise AnalyticsError(f"未知指标 {name!r}，{entity} 可用指标：{', '.join(valid)}")
    if spec.entity != entity:
        raise AnalyticsError(
            f"指标 {name} 属于实体 {spec.entity}，不能用于 {entity}"
        )
    return spec


def _dimension(entity: str, name: str) -> DimensionSpec:
    spec = DIMENSIONS_BY_ENTITY.get((entity, name))
    if spec is None:
        valid = [d.name for d in DIMENSIONS_BY_ENTITY.values() if d.entity == entity]
        raise AnalyticsError(
            f"未知维度 {name!r}，{entity} 可用维度：{', '.join(valid) or '无'}"
        )
    return spec


def _filter_spec(entity: str, name: str) -> FilterSpec:
    spec = ENTITIES[entity]
    for f in spec.filters:
        if f.name == name:
            return f
    valid = [f.name for f in spec.filters]
    raise AnalyticsError(f"未知过滤项 {name!r}，{entity} 可用：{', '.join(valid)}")


# ---------------------------------------------------------------- 过滤条件


def build_filters(entity: str, filters: dict[str, Any] | None) -> list[Any]:
    """把过滤字典编译成 SQLAlchemy 条件。空值忽略，非法值报可读错误。"""
    if not filters:
        return []

    spec = _entity(entity)
    conds: list[Any] = []

    for key, value in filters.items():
        if value is None or value == "":
            continue
        fs = _filter_spec(entity, key)

        if fs.kind == "enum":
            allowed = ENUMS.get(fs.enum or "", {})
            if value not in allowed:
                raise AnalyticsError(
                    f"{key} 取值 {value!r} 不合法，可用：{', '.join(allowed) or '无'}"
                )
            conds.append(getattr(spec.model, key) == value)

        elif fs.kind == "uuid":
            conds.append(getattr(spec.model, key) == value)

        elif fs.kind == "date":
            day = value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(str(value))
            if key.endswith("_from"):
                conds.append(spec.time_attr >= datetime.combine(day, time.min).astimezone())
            else:
                upper = datetime.combine(day + timedelta(days=1), time.min).astimezone()
                conds.append(spec.time_attr < upper)

        elif fs.kind == "text":
            text = str(value).strip()
            if not text:
                continue
            if key == "keyword":
                like = f"%{text}%"
                if spec.keyword_builder is not None:
                    conds.append(spec.keyword_builder(like))
                else:
                    conds.append(or_(*[attr.ilike(like) for attr in spec.keyword_attrs]))
            else:
                # 非关键词的自由文本过滤（如审计的 action）按等值处理
                conds.append(getattr(spec.model, key) == text)
        else:  # pragma: no cover - 语义层自身错误
            raise AnalyticsError(f"过滤项 {key} 的类型 {fs.kind} 尚未实现")

    return conds


# ---------------------------------------------------------------- 聚合


def _time_expr(spec: EntitySpec, grain: str):
    if grain not in TIME_GRAINS:
        raise AnalyticsError(
            f"时间粒度 {grain!r} 不合法，可用：{', '.join(TIME_GRAINS)}"
        )
    if spec.name not in ("users", "marks", "attachments", "audit_logs"):
        raise AnalyticsError(f"实体 {spec.name} 没有可用的时间字段，不支持时间粒度")
    return func.to_char(func.date_trunc(grain, spec.time_attr), TIME_GRAINS[grain])


def aggregate(
    db: Session,
    *,
    entity: str,
    metrics: list[str],
    dimensions: list[str] | None = None,
    filters: dict[str, Any] | None = None,
    time_grain: str | None = None,
    order: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """按 指标 × 维度 × 过滤 × 时间粒度 聚合，返回结构化结果。"""
    spec = _entity(entity)
    if not metrics:
        raise AnalyticsError("metrics 不能为空，至少给一个指标")

    metric_specs = [_metric(entity, m) for m in metrics]
    dim_specs = [_dimension(entity, d) for d in (dimensions or [])]
    if len({d.name for d in dim_specs}) != len(dim_specs):
        raise AnalyticsError("dimensions 里有重复项")

    limit = max(1, min(int(limit), MAX_AGG_ROWS))
    if order is not None and order not in ("value_desc", "value_asc", "key_asc"):
        raise AnalyticsError("order 只能是 value_desc / value_asc / key_asc")

    needs: set[str] = set()
    for m in metric_specs:
        needs.update(m.needs)
    for d in dim_specs:
        needs.update(d.needs)

    key_exprs = [d.builder().label(d.name) for d in dim_specs]
    if time_grain:
        key_exprs.append(_time_expr(spec, time_grain).label("period"))
    value_exprs = [m.builder().label(m.name) for m in metric_specs]

    stmt = select(*key_exprs, *value_exprs).select_from(spec.model)
    for need in sorted(needs):
        target, onclause = JOIN_SPECS[(entity, need)]
        stmt = stmt.outerjoin(target, onclause)

    conds = build_filters(entity, filters)
    if conds:
        stmt = stmt.where(and_(*conds))
    if key_exprs:
        stmt = stmt.group_by(*key_exprs)

    if order == "key_asc" and key_exprs:
        stmt = stmt.order_by(key_exprs[0].asc())
    elif order == "value_asc":
        stmt = stmt.order_by(value_exprs[0].asc())
    elif order == "value_desc":
        stmt = stmt.order_by(value_exprs[0].desc())
    elif time_grain:
        # 时间序列默认按时间正序，否则趋势图读不出来
        stmt = stmt.order_by(key_exprs[-1].asc())
    else:
        stmt = stmt.order_by(value_exprs[0].desc())

    stmt = stmt.limit(limit)

    rows = [_normalize(dict(r)) for r in db.execute(stmt).mappings().all()]
    truncated = len(rows) >= limit and limit < MAX_AGG_ROWS

    # 占比在服务里算好：模型算百分比很容易错，且口径要统一
    ratio_key = f"{metric_specs[0].name}_pct"
    if len(metric_specs) == 1 and dim_specs and not time_grain and not truncated:
        total = sum(float(r.get(metric_specs[0].name) or 0) for r in rows)
        for row in rows:
            value = float(row.get(metric_specs[0].name) or 0)
            row[ratio_key] = round(value / total * 100, 1) if total else 0.0

    columns = [c.name for c in key_exprs] + [m.name for m in metric_specs]
    if any(ratio_key in r for r in rows):
        columns.append(ratio_key)

    return {
        "rows": rows,
        "row_count": len(rows),
        "columns": columns,
        "meta": {
            "entity": entity,
            "entityLabel": spec.label,
            "metrics": {m.name: {"label": m.label, "unit": m.unit} for m in metric_specs},
            "dimensions": [d.name for d in dim_specs],
            "timeGrain": time_grain,
            "filters": {k: v for k, v in (filters or {}).items() if v not in (None, "")},
            "limit": limit,
            "truncated": truncated,
            **({"ratioBasis": "按当前过滤条件下的各组合计"} if columns and columns[-1] == ratio_key else {}),
        },
    }


# ---------------------------------------------------------------- 明细检索


def find_records(
    db: Session,
    *,
    entity: str,
    filters: dict[str, Any] | None = None,
    fields: list[str] | None = None,
    order: str = "-createdAt",
    limit: int = 10,
) -> dict[str, Any]:
    """按条件列明细。敏感字段（手机号）输出前脱敏。"""
    spec = _entity(entity)
    by_name = {f.name: f for f in spec.fields}

    # 默认不带 id：UUID 对「谁、哪几条」没有信息量，只会挤掉姓名和岗位
    chosen = fields or [f.name for f in spec.fields if f.name != "id"][:6]
    unknown = [f for f in chosen if f not in by_name]
    if unknown:
        raise AnalyticsError(
            f"未知字段 {', '.join(unknown)}，{entity} 可用字段：{', '.join(by_name)}"
        )
    field_specs = [by_name[f] for f in chosen]

    limit = max(1, min(int(limit), MAX_FIND_ROWS))

    stmt: Select = select(*[f.attr.label(f.name) for f in field_specs]).select_from(spec.model)
    conds = build_filters(entity, filters)
    if conds:
        stmt = stmt.where(and_(*conds))

    direction = "desc"
    order_field = order or "-createdAt"
    if order_field.startswith("-"):
        order_field = order_field[1:]
    else:
        direction = "asc" if order_field != "-createdAt" else "desc"
    if order_field not in by_name:
        raise AnalyticsError(
            f"排序字段 {order_field!r} 不存在，{entity} 可用：{', '.join(by_name)}"
        )
    col = by_name[order_field].attr
    stmt = stmt.order_by(col.desc() if direction == "desc" else col.asc()).limit(limit + 1)

    raw = db.execute(stmt).mappings().all()
    truncated = len(raw) > limit
    rows = [_normalize(dict(r)) for r in raw[:limit]]

    for row in rows:
        for f in field_specs:
            if f.sensitive and isinstance(row.get(f.name), str):
                row[f.name] = _mask_phone(row[f.name])

    return {
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "meta": {
            "entity": entity,
            "entityLabel": spec.label,
            "fields": {
                f.name: {"label": f.label, "sensitive": f.sensitive} for f in field_specs
            },
            "filters": {k: v for k, v in (filters or {}).items() if v not in (None, "")},
            "order": order_field + (" desc" if direction == "desc" else " asc"),
            "limit": limit,
        },
    }


# ---------------------------------------------------------------- 能力发现


def describe(entity: str | None = None) -> dict[str, Any]:
    """给模型看的能力清单。entity 为空时返回全部实体。"""
    names = [entity] if entity else list(ENTITIES)
    out: dict[str, Any] = {"entities": {}, "enums": ENUMS, "timeGrains": list(TIME_GRAINS)}

    for name in names:
        spec = _entity(name)
        out["entities"][name] = {
            "label": spec.label,
            "description": spec.description,
            "metrics": {
                m.name: {
                    "label": m.label,
                    "unit": m.unit,
                    "description": m.description,
                    "requiresJoins": list(m.needs),
                }
                for m in METRICS.values()
                if m.entity == name
            },
            "dimensions": {
                d.name: {"label": d.label, "description": d.description}
                for d in DIMENSIONS_BY_ENTITY.values()
                if d.entity == name
            },
            "filters": {
                f.name: {
                    "label": f.label,
                    "kind": f.kind,
                    "description": f.description,
                    **({"enumValues": list(ENUMS[f.enum])} if f.enum else {}),
                }
                for f in spec.filters
            },
            "fields": {f.name: f.label for f in spec.fields},
        }
    return out


# ---------------------------------------------------------------- 工具函数


def _mask_phone(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) < 7:
        return "****"
    return f"{digits[:3]}****{digits[-4:]}"


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    for key, value in row.items():
        if isinstance(value, datetime):
            row[key] = value.isoformat(timespec="seconds")
        elif isinstance(value, Decimal):
            row[key] = float(value)
        elif hasattr(value, "hex") and type(value).__name__ == "UUID":
            row[key] = str(value)
    return row


# 供 AI 的 SQL 工具复用同一套值规范化
normalize_row = _normalize


def count_users(db: Session, filters: dict[str, Any] | None = None) -> int:
    """后台列表的分页总数，与 AI 的 user_count 走同一套过滤。"""
    stmt = select(func.count()).select_from(User)
    conds = build_filters("users", filters)
    if conds:
        stmt = stmt.where(and_(*conds))
    return db.scalar(stmt) or 0
