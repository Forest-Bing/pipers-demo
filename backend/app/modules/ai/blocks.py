"""把工具结果转成前端可渲染的结构化块。

之所以不让模型自己拼表格：模型排版会漂移（列顺序、单位、截断标记都不稳定），
而工具结果本身已经带 columns 与 label，直接映射成块最稳，也省 token。

块类型（前端 P1 按此渲染）：
  table   —— 常规结果表，列带中文 label
  chart   —— 单指标 + 维度/时间序列，给柱状或折线
  note    —— 截断、脱敏、口径提示
  action  —— 账号变更单：逐条变更前/后 + 确认与取消按钮（状态真值在 ai_proposals）
  sources —— 本次回答用了哪些工具、各返回多少行（透明可审计）
"""

from __future__ import annotations

from typing import Any

from app.modules.analytics.semantics import DIMENSIONS_BY_ENTITY

MAX_TABLE_ROWS = 20

# 语义层里的英文指标名 → 展示后缀
_CN_UNIT = {"pct": "%", "count": " 条"}

_ROLE_LABEL = {"admin": "管理员", "user": "普通用户"}
_STATUS_LABEL = {"active": "在册", "disabled": "停用"}

# 枚举值 → 界面文案。语义层 ENUMS 里存的是「值的业务解释」（长句），
# 不能直接当标签用；表格里必须显示中文，否则界面会冒出 disabled / user 这种原始值。
_ENUM_LABELS: dict[str, dict[str, str]] = {
    "role": {"admin": "管理员", "user": "普通用户"},
    "status": {"active": "在册", "disabled": "停用"},
    "kind": {"alert": "警告", "info": "信息"},
    "type": {
        "stake": "普通杆",
        "stake-test": "测试杆",
        "valve": "阀门",
        "image": "照片",
        "audio": "录音",
    },
}

# 只保留日期，表格里带时区的完整时间戳既挤又没人看
_DATE_ONLY = {"createdAt", "updatedAt", "created_at", "updated_at", "period"}


def _display_value(key: str, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    mapped = _ENUM_LABELS.get(key, {}).get(value)
    if mapped:
        return mapped
    if key in _DATE_ONLY and len(value) >= 10 and value[4:5] == "-":
        return value[:10]
    return value


def _decorate(rows: list[dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
    """按列把枚举与时间戳换成可读形式，不修改工具原始结果。"""
    return [{k: (_display_value(k, v) if k in keys else v) for k, v in row.items()} for row in rows]


def _metric_label(res: dict[str, Any], key: str) -> str:
    metrics = (res.get("meta") or {}).get("metrics") or {}
    if key in metrics:
        info = metrics[key]
        unit = info.get("unit")
        return f"{info.get('label') or key}" + (f"（{unit}）" if unit else "")
    if key.endswith("_pct"):
        base = key[: -len("_pct")]
        info = metrics.get(base) or {}
        return f"{(info.get('label') or base)}占比"
    return key


def _field_label(res: dict[str, Any], key: str) -> str:
    fields = (res.get("meta") or {}).get("fields") or {}
    info = fields.get(key) or {}
    return info.get("label") or key


def _dim_label(res: dict[str, Any], key: str) -> str:
    if key == "period":
        grain = (res.get("meta") or {}).get("timeGrain") or ""
        return {"day": "日期", "week": "周", "month": "月份", "quarter": "季度", "year": "年份"}.get(
            grain, "时间"
        )
    entity = (res.get("meta") or {}).get("entity")
    spec = DIMENSIONS_BY_ENTITY.get((entity, key))
    if spec is not None:
        return spec.label
    return key


def _action_block(data: dict[str, Any]) -> dict[str, Any]:
    """变更单块。这里只做展示映射，状态由提案表说了算（读接口会覆盖）。"""
    kind = str(data.get("kind") or "")
    counts = data.get("counts") or {}
    rows = data.get("rows") or []
    display: list[dict[str, Any]] = []

    if kind == "user_create":
        columns = [
            {"key": "name", "label": "姓名"},
            {"key": "phone", "label": "手机号"},
            {"key": "position", "label": "岗位"},
            {"key": "role", "label": "角色"},
            {"key": "verdict", "label": "判定"},
        ]
        for row in rows:
            verdict = str(row.get("verdict") or "")
            note = "可创建" if verdict == "ok" else str(row.get("reason") or "不可创建")
            display.append(
                {
                    "name": row.get("name") or "—",
                    "phone": row.get("phone") or "—",
                    "position": row.get("position") or "—",
                    "role": _ROLE_LABEL.get(str(row.get("role")), row.get("role")),
                    "verdict": note,
                }
            )
        title = "变更单 · 新建账号"
    else:
        columns = [
            {"key": "name", "label": "姓名"},
            {"key": "phone", "label": "手机号"},
            {"key": "position", "label": "岗位"},
            {"key": "change", "label": "变更"},
            {"key": "verdict", "label": "判定"},
        ]
        for row in rows:
            verdict = str(row.get("verdict") or "")
            note = "可执行" if verdict == "ok" else str(row.get("reason") or "不可执行")
            before = _STATUS_LABEL.get(str(row.get("statusBefore")), str(row.get("statusBefore")))
            after = _STATUS_LABEL.get(str(row.get("statusAfter")), str(row.get("statusAfter")))
            display.append(
                {
                    "name": row.get("name") or "—",
                    "phone": row.get("phone") or "—",
                    "position": row.get("position") or "—",
                    "change": f"{before} → {after}",
                    "verdict": note,
                }
            )
        title = "变更单 · 停用/启用账号"

    return {
        "type": "action",
        "proposalId": data.get("proposalId"),
        "kind": kind,
        "title": title,
        "summary": data.get("summary") or "",
        "status": data.get("status") or "pending",
        "expiresAt": data.get("expiresAt"),
        "action": data.get("action"),
        "columns": columns,
        "rows": display[:MAX_TABLE_ROWS],
        "counts": counts,
        "result": None,
    }


def build_blocks(
    *,
    tool_name: str,
    args: dict[str, Any],
    result: dict[str, Any],
) -> list[dict[str, Any]]:
    """一个工具调用 → 若干块。失败或有错的调用不产生块（由 toolCalls 记录）。"""
    if not result.get("ok"):
        return []

    data = result.get("data") or {}
    rows = data.get("rows") or []
    columns = data.get("columns") or []
    meta = data.get("meta") or {}
    blocks: list[dict[str, Any]] = []

    # 写工具：只出变更单，明细表由 _action_block 自己拼（列是中文的，不再走语义层）
    if tool_name in ("stage_user_create", "stage_user_change"):
        blocks.append(_action_block(data))
        return blocks

    if tool_name == "describe_data":
        entities = data.get("entities") or {}
        blocks.append(
            {
                "type": "note",
                "text": f"可查实体 {len(entities)} 个：{'、'.join(v.get('label', k) for k, v in entities.items())}",
            }
        )
        return blocks

    if not rows:
        blocks.append({"type": "note", "text": "本次查询没有匹配记录"})
        return blocks

    if tool_name == "find_records":
        fields = list((meta.get("fields") or {}).keys()) or list(rows[0].keys())
        # 主键对「这是谁、哪几条」没有任何信息量，还会把姓名、状态挤到横向滚动条外。
        # 模型有时会主动要 id（默认字段已经排除），这里再兜一层。
        without_id = [f for f in fields if f not in ("id",)]
        fields = without_id or fields
        shown = rows[:MAX_TABLE_ROWS]
        blocks.append(
            {
                "type": "table",
                "title": f"{meta.get('entityLabel') or meta.get('entity') or '明细'}（{data.get('row_count')} 条）",
                "columns": [
                    {"key": f, "label": _field_label(data, f)} for f in fields
                ],
                "rows": _decorate(shown, fields),
                "meta": {
                    "entity": meta.get("entity"),
                    "truncated": bool(data.get("truncated")) or len(rows) > len(shown),
                },
            }
        )
        blocks.append({"type": "note", "text": "手机号已脱敏"})
        return blocks

    if tool_name == "run_readonly_sql":
        cols = data.get("columns") or list(rows[0].keys())
        shown = rows[:MAX_TABLE_ROWS]
        blocks.append(
            {
                "type": "table",
                "title": f"查询结果（{data.get('row_count')} 行）",
                "columns": [{"key": c, "label": c} for c in cols],
                "rows": shown,
                "meta": {"sql": bool(data.get("sql")), "truncated": bool(data.get("truncated"))},
            }
        )
        if data.get("truncated"):
            blocks.append(
                {"type": "note", "text": f"已达到 {meta.get('rowCap')} 行上限，结果被截断"}
            )
        return blocks

    # aggregate
    dims = [c for c in columns if c not in (meta.get("metrics") or {}) and not c.endswith("_pct")]
    values = [c for c in columns if c not in dims]
    shown = rows[:MAX_TABLE_ROWS]

    title_parts = [meta.get("entityLabel") or meta.get("entity") or "统计"]
    if dims:
        title_parts.append("按" + "、".join(_dim_label(data, d) for d in dims))
    title = " · ".join(title_parts)

    blocks.append(
        {
            "type": "table",
            "title": title,
            "columns": [
                {"key": d, "label": _dim_label(data, d)} for d in dims
            ]
            + [{"key": v, "label": _metric_label(data, v)} for v in values],
            "rows": _decorate(shown, dims),
            "meta": {
                "entity": meta.get("entity"),
                "timeGrain": meta.get("timeGrain"),
                "filters": meta.get("filters") or {},
                "truncated": bool(meta.get("truncated")) or len(rows) > len(shown),
            },
        }
    )

    # 趋势 / 分布给一张图，前端拿到就能画
    numeric = [v for v in values if not v.endswith("_pct")]
    if numeric and dims and len(rows) >= 2:
        x_key = dims[0]
        is_time = "period" in dims
        blocks.append(
            {
                "type": "chart",
                "kind": "line" if is_time else "bar",
                "title": title,
                "x": {"key": x_key, "label": _dim_label(data, x_key)},
                "series": [{"key": v, "label": _metric_label(data, v)} for v in numeric[:2]],
                "rows": [
                    {**{x_key: _display_value(x_key, r.get(x_key))},
                     **{v: r.get(v) for v in numeric[:2]}}
                    for r in shown
                ],
            }
        )

    if meta.get("truncated"):
        blocks.append(
            {"type": "note", "text": f"分组数超过 {meta.get('limit')}，仅显示前 {len(shown)} 组"}
        )
    if (meta.get("filters") or {}):
        readable = "、".join(f"{k}={v}" for k, v in meta["filters"].items() if v not in (None, ""))
        if readable:
            blocks.append({"type": "note", "text": f"已按 {readable} 过滤"})

    return blocks


