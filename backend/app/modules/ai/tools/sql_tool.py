"""只读 SQL 兜底工具。

领域工具覆盖不到的问题由模型写 SQL 解决，但执行前必须过护栏：
1. 只允许单条 SELECT / WITH
2. 表名白名单（系统表、AI 内部表一律拒绝）
3. 事务级 READ ONLY —— 这是最后一道闸，即便前面的正则被绕过也写不进去
4. statement_timeout 限时
5. 外层强制 LIMIT，超出即标记 truncated
6. 输出前对手机号列脱敏
失败时把 PostgreSQL 的错误原文回给模型，让它自己改 SQL 重试。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import engine
from app.modules.ai.registry import register
from app.services.analytics import normalize_row

ALLOWED_TABLES = {"users", "marks", "keypoints", "pipelines", "attachments", "audit_logs"}
MAX_SQL_LEN = 4000

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|vacuum|"
    r"analyze|call|do|declare|begin|commit|rollback|set|reset|listen|notify|prepare|"
    r"execute|lock|merge|upsert|into|dblink|pg_read_file|pg_ls_dir|lo_import|lo_export)\b",
    re.I,
)
_TABLE_REF = re.compile(r"\b(?:from|join)\s+([a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)?)", re.I)
_CTE_NAME = re.compile(r"(?:\bwith\b|,)\s+([a-zA-Z_]\w*)\s+as\s*\(", re.I)
_PHONE_COL = re.compile(r"phone", re.I)


def _clean(sql: str) -> str:
    sql = _BLOCK_COMMENT.sub(" ", sql)
    sql = _LINE_COMMENT.sub(" ", sql)
    sql = sql.strip()
    if sql.endswith(";"):
        sql = sql[:-1].strip()
    return sql


def _mask(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) < 7:
        return value
    return f"{digits[:3]}****{digits[-4:]}"


def _validate(sql: str) -> str:
    if not sql:
        raise ValueError("sql 不能为空")
    if len(sql) > MAX_SQL_LEN:
        raise ValueError(f"sql 过长（上限 {MAX_SQL_LEN} 字符）")
    if ";" in sql:
        raise ValueError("只允许单条语句，请去掉分号与多语句")
    if not re.match(r"^(select|with)\b", sql, re.I):
        raise ValueError("只允许 SELECT 或 WITH 开头的只读查询")

    hit = _FORBIDDEN.search(sql)
    if hit:
        raise ValueError(f"检测到不允许的关键字 {hit.group(0)!r}，本工具只能做只读查询")

    ctes = {name.lower() for name in _CTE_NAME.findall(sql)}
    refs = _TABLE_REF.findall(sql)
    unknown = []
    for ref in refs:
        name = ref.lower()
        if "." in name:
            schema, _, table = name.partition(".")
            if schema != "public" or table not in ALLOWED_TABLES:
                unknown.append(ref)
            continue
        if name not in ALLOWED_TABLES and name not in ctes:
            unknown.append(ref)

    if unknown:
        raise ValueError(
            f"表 {', '.join(sorted(set(unknown)))} 不在可查范围内，"
            f"允许：{', '.join(sorted(ALLOWED_TABLES))}"
        )
    return sql


@register(
    name="run_readonly_sql",
    description=(
        "兜底：当 aggregate / find_records 无法表达时，直接写只读 SELECT。"
        "只能查这几张表：users, marks, keypoints, pipelines, attachments, audit_logs；"
        "只允许单条 SELECT/WITH，禁止任何写操作。结果最多返回 "
        f"{settings.ai_sql_row_cap} 行，超时 {settings.ai_sql_timeout_ms}ms。"
        "能用 aggregate 解决的优先用 aggregate。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "sql": {"type": "string", "description": "单条 PostgreSQL SELECT 语句"}
        },
        "required": ["sql"],
        "additionalProperties": False,
    },
)
def run_readonly_sql(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    sql = _validate(_clean(str(args.get("sql") or "")))

    cap = settings.ai_sql_row_cap
    wrapped = f"SELECT * FROM (\n{sql}\n) AS _ai_q LIMIT {cap + 1}"

    try:
        with engine.begin() as conn:
            # 只读事务 + 超时：即使正则被绕过，也写不进、跑不久
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {int(settings.ai_sql_timeout_ms)}"))
            result = conn.execute(text(wrapped))
            columns = list(result.keys())
            raw = result.mappings().all()
    except Exception as exc:
        # 把 PG 的原始报错回给模型，便于它自纠
        raise ValueError(f"SQL 执行失败：{str(exc)[:300]}") from exc

    truncated = len(raw) > cap
    rows = []
    for mapping in raw[:cap]:
        row = normalize_row(dict(mapping))
        for key in list(row):
            if _PHONE_COL.search(key):
                row[key] = _mask(row[key])
        rows.append(row)

    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "sql": sql[:500],
        "meta": {"rowCap": cap, "timeoutMs": settings.ai_sql_timeout_ms},
    }
