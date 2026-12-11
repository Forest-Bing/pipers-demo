"""LLM 接入层。

只依赖标准库（urllib），不额外引入 HTTP 客户端：
后端要跑在客户内网的一台普通机器上，少一个依赖就少一次装包失败的机会。

两套实现共用 `stream()` 事件协议，agent 只认事件不认厂商：
    {"type": "text",       "text": "..."}                 # 增量文本
    {"type": "tool_calls", "calls": [ToolCall, ...]}      # 本轮的工具调用（整轮结束后一次性给出）
    {"type": "usage",      "usage": {...}}                # token 用量（可能没有）
    {"type": "finish",     "reason": "stop|tool_calls"}   # 本轮结束

MockProvider 不是「假数据占位」：它按关键词决定调哪个工具，再用真实工具返回的
结果拼答案。目的是在没有 API Key 的情况下把 agent 循环、SSE 链路、落库全部跑通；
填上 Key 后只改 .env，其余代码零改动。
"""

from __future__ import annotations

import json
import re
import urllib.error
from datetime import date, timedelta
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.config import settings


class LLMError(RuntimeError):
    """调用模型失败。消息里绝不含 Key。"""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str = ""  # 原始 JSON 字符串，由 agent 负责解析与容错

    def parsed(self) -> dict[str, Any]:
        raw = (self.arguments or "").strip()
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}


@dataclass
class Round:
    """一轮模型的完整产出（流式与非流式最终都收敛成它）。"""

    content: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    finish_reason: str = "stop"


class Provider(Protocol):
    name: str
    model: str

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Iterator[dict[str, Any]]: ...


# ---------------------------------------------------------------- OpenAI 兼容


class OpenAICompatProvider:
    """DeepSeek / Qwen / Moonshot / 任何 OpenAI 兼容端点。"""

    name = "deepseek"
    model = settings.llm_model
    path = "/chat/completions"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.llm_api_key
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.model = model or settings.llm_model

    # —— HTTP 细节

    def _request(self, payload: dict[str, Any]) -> urllib.request.Request:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return urllib.request.Request(
            f"{self.base_url}{self.path}",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "Authorization": f"Bearer {self.api_key}",
            },
        )

    def _open(self, payload: dict[str, Any]):
        if not self.api_key:
            raise LLMError("未配置 LLM_API_KEY，无法调用真实模型")
        try:
            return urllib.request.urlopen(
                self._request(payload), timeout=settings.llm_timeout
            )
        except urllib.error.HTTPError as exc:
            detail = _read_error(exc)
            raise LLMError(f"模型返回 HTTP {exc.code}：{detail}") from None
        except urllib.error.URLError as exc:
            raise LLMError(f"连不上模型服务（{self.base_url}）：{exc.reason}") from None
        except TimeoutError:
            raise LLMError(f"模型超时（{settings.llm_timeout}s）") from None

    # —— 流式

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Iterator[dict[str, Any]]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": settings.llm_max_tokens,
            "temperature": 0.1,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        resp = self._open(payload)
        # tool_calls 的增量是按 index 分片下发的，必须自己拼
        slots: dict[int, dict[str, str]] = {}
        finish = "stop"

        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue  # 心跳/半包，跳过即可

                if chunk.get("usage"):
                    yield {"type": "usage", "usage": _usage(chunk["usage"])}

                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yield {"type": "text", "text": delta["content"]}
                    for part in delta.get("tool_calls") or []:
                        idx = int(part.get("index") or 0)
                        slot = slots.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if part.get("id"):
                            slot["id"] = part["id"]
                        fn = part.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
        finally:
            resp.close()

        if slots:
            calls = [
                ToolCall(
                    id=slot["id"] or f"call_{idx}",
                    name=slot["name"],
                    arguments=slot["arguments"],
                )
                for idx, slot in sorted(slots.items())
                if slot["name"]
            ]
            if calls:
                yield {"type": "tool_calls", "calls": calls}
                finish = "tool_calls"

        yield {"type": "finish", "reason": finish}


# ---------------------------------------------------------------- 本地假模型

MOCK_MARK = "（mock 模式：以下结论来自真实工具查库，措辞由本地规则生成）"


def _chunks(text: str, size: int = 8) -> Iterator[str]:
    """假模型按小片吐字，让前端能验证「打字机」式的流式渲染。"""
    for index in range(0, len(text), size):
        yield text[index : index + size]


class MockProvider:
    """无 Key 时用的本地实现：关键词 → 工具调用 → 工具结果 → 结论。

    刻意不复刻模型的自然语言能力，只保证**数据是真的**（走同一套工具与 SQL 护栏）。
    规则覆盖到「常见问法能走通」即可；真模型接入后这套实现只剩开发期兜底的作用。
    """

    name = "mock"
    model = "mock-rules"

    # 实体关键词，命中顺序即优先级
    _ENTITY = (
        ("audit_logs", ("审计", "日志", "audit")),
        ("attachments", ("附件", "图片", "照片", "录音", "attachment")),
        ("marks", ("标记", "图钉", "mark")),
        ("keypoints", ("关键点", "桩", "阀", "keypoint")),
        ("pipelines", ("管线", "pipeline")),
        ("users", ("用户", "账号", "人员", "user", "人")),
    )
    _DIMENSION = (
        ("position", ("职位", "岗位", "工种")),
        ("role", ("角色", "权限")),
        ("status", ("状态", "启用", "停用", "在册")),
        ("kind", ("告警", "信息", "类型", "类别")),
        ("type", ("类型", "类别")),
        ("action", ("动作", "操作")),
        ("target_type", ("对象",)),
    )
    # 实体专属维度：marks 的「职位」指的是提交人职位，不是用户表的 position
    _SPECIFIC_DIMENSION = {
        # 用户说「类型」时指的是岗位（业务口径），不是 role
        "users": (("position", ("类型", "类别")),),
        "marks": (("creator_position", ("职位", "岗位")), ("keypoint_type", ("关键点", "杆", "阀"))),
        "keypoints": (("pipeline_code", ("管线",)),),
        "attachments": (("type", ("图片", "照片", "录音")),),
    }
    _METRIC = {
        "users": "user_count",
        "marks": "mark_count",
        "keypoints": "keypoint_count",
        "attachments": "attachment_count",
        "audit_logs": "audit_count",
        "pipelines": "pipeline_count",
    }
    # 指标关键词：命中就替换默认指标
    _METRIC_HINT = (
        ("users_with_marks", ("提交过标记", "有标记的人", "提交过", "标记的人")),
        ("marks_per_user", ("平均", "人均")),
    )
    # 越界 / 写操作：直接拒答，一次工具都不调
    _REFUSAL = (
        "预测", "未来", "下个月", "明年", "为什么", "原因", "满意度", "评价",
        "建议", "看法", "清空", "删除", "修改", "导出", "密码", "密码是",
    )
    _NAME_STOP = (
        "多少", "几个", "哪些", "全部", "所有", "用户", "标记", "账号", "人员",
        "的", "职位", "岗位", "状态", "角色", "平均", "每人", "每个", "最多", "最少",
    )

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Iterator[dict[str, Any]]:
        available = {t["function"]["name"] for t in tools}

        # 只看「本次提问之后」的工具结果：few-shot 里也带着一条 role=tool 的示例，
        # 不能把它当成真实执行结果，否则第一轮就直接收尾了。
        last_user = max(
            (i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1
        )
        tool_msgs = [m for m in messages[last_user + 1 :] if m.get("role") == "tool"]
        if tool_msgs:
            text = self._summarize(tool_msgs[-1])
            for piece in _chunks(text):
                yield {"type": "text", "text": piece}
            yield {"type": "usage", "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
            yield {"type": "finish", "reason": "stop"}
            return

        question = next(
            (m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"),
            "",
        )

        # 越界与写操作：先拒答，不查库
        if any(word in question for word in self._REFUSAL):
            for piece in _chunks(self._refusal_text()):
                yield {"type": "text", "text": piece}
            yield {"type": "finish", "reason": "stop"}
            return

        if "describe_data" in available and any(
            k in question for k in ("能查什么", "有哪些数据", "支持哪些", "能做什么")
        ):
            yield {
                "type": "tool_calls",
                "calls": [ToolCall(id="mock_1", name="describe_data", arguments="{}")],
            }
            yield {"type": "finish", "reason": "tool_calls"}
            return

        name = self._name(question)
        entity = self._entity(question)

        # 「某某提交了几条标记」必须跨表，只有 SQL 能表达
        if name and "标记" in question and ("提交" in question or "报" in question):
            sql = (
                "SELECT count(*) AS n FROM marks m JOIN users u ON u.id = m.created_by_id "
                f"WHERE u.name = '{name}'"
            )
            yield {
                "type": "tool_calls",
                "calls": [
                    ToolCall(
                        id="mock_1",
                        name="run_readonly_sql",
                        arguments=json.dumps({"sql": sql}, ensure_ascii=False),
                    )
                ],
            }
            yield {"type": "finish", "reason": "tool_calls"}
            return

        # 「都有谁 / 哪几个」要的是名单而不是数字
        if any(k in question for k in ("谁", "名单", "列出", "明细", "哪几个", "是哪")) and (
            "find_records" in available
        ):
            yield self._call(
                "find_records",
                {"entity": entity, "filters": self._filters(question, entity, name), "limit": 10},
                available,
            )
            return

        # 「张建国的职位和状态」「姓张的有哪几个」这类要看人，不是数字
        if name and entity == "users":
            profile = any(k in question for k in ("职位", "状态", "资料", "信息", "是谁"))
            roster = any(k in question for k in ("哪几个", "哪些", "都有谁", "是哪"))
            if profile or roster:
                yield self._call(
                    "find_records",
                    {"entity": "users", "filters": {"keyword": name}, "limit": 5 if profile else 10},
                    available,
                )
                return

        metric = self._METRIC.get(entity, "user_count")
        for hint, words in self._METRIC_HINT:
            if any(w in question for w in words):
                metric = hint
                if hint in ("users_with_marks", "marks_per_user"):
                    entity = "users"
                break

        args: dict[str, Any] = {"entity": entity, "metrics": [metric]}
        dimension = self._dimension(question, entity)
        if dimension and re.search(r"(有|还有)(没有)?[^吗？]{0,8}(吗|么)", question):
            dimension = None  # 「段长里有停用的吗」问的是有没有，不是分布
        if dimension:
            args["dimensions"] = [dimension]
        if any(k in question for k in ("每月", "趋势", "按月", "每个月", "月度")):
            args["time_grain"] = "month"
        filters = self._filters(question, entity, name)
        if dimension:
            filters.pop(dimension, None)  # 已按该维度分组，再过滤只会剩一行
        if filters:
            args["filters"] = filters
        args["limit"] = 20

        yield self._call("aggregate", args, available)

    # —— 规则

    def _call(self, name: str, args: dict[str, Any], available: set[str]):
        """挑一个可用的工具生成调用事件；工具没注册就退回 aggregate。"""
        if name not in available:
            name = "aggregate"
        return {
            "type": "tool_calls",
            "calls": [
                ToolCall(id="mock_1", name=name, arguments=json.dumps(args, ensure_ascii=False))
            ],
        }

    def _refusal_text(self) -> str:
        return (
            "这个问题我只能说无法回答：系统里记录的是已经发生的数据（用户、标记、关键点、"
            "管线和审计日志），既不做预测，也没有主观评价和操作原因，更不提供写操作。"
            "想查已有数据的话，我可以按条件统计，或列出具体名单。" + MOCK_MARK
        )

    def _entity(self, q: str) -> str:
        if "每个用户" in q or "各用户" in q or ("用户" in q and "标记数" in q):
            return "users"
        for entity, words in self._ENTITY:
            if any(word in q for word in words):
                return entity
        return "users"

    def _dimension(self, q: str, entity: str) -> str | None:
        for dim, words in self._SPECIFIC_DIMENSION.get(entity, ()):
            if any(word in q for word in words):
                return dim
        # 「管理员和普通用户的占比」问的是角色分布；只有单问「有几个管理员」时不能分组
        if entity == "users" and (
            ("管理员" in q or "普通用户" in q)
            and any(word in q for word in ("占比", "比例", "各", "分布"))
        ):
            return "role"
        allowed = {
            "users": {"position", "role", "status"},
            "keypoints": {"type", "pipeline_code"},
            "attachments": {"type"},
            "audit_logs": {"action", "target_type"},
        }.get(entity, set())
        for dim, words in self._DIMENSION:
            if dim in allowed and any(word in q for word in words):
                return dim
        return None

    def _name(self, q: str) -> str:
        for pattern in (
            r"叫([\u4e00-\u9fa5]{2,4})的",
            r"名为([\u4e00-\u9fa5]{2,4})的",
            r"([\u4e00-\u9fa5]{2,4})(?:提交|的职位|的账号|的标记|这个人|的资料|是谁)",
            r"[「“\"]([\u4e00-\u9fa5]{2,4})[」”\"]",
        ):
            m = re.search(pattern, q)
            if m:
                candidate = m.group(1)
                if not any(stop in candidate for stop in self._NAME_STOP):
                    return candidate
        return ""

    def _filters(self, q: str, entity: str, name: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {}
        if entity == "users":
            # 状态与职位可以同时成立（「巡线工里停用的」），所以不是 elif
            if "停用" in q or "禁用" in q:
                out["status"] = "disabled"
            elif "在册" in q or "启用" in q or "正常" in q:
                out["status"] = "active"
            if "管理员" in q:
                out["role"] = "admin"
            for position in ("巡线工", "段长", "现场代表", "技术员", "监控室值班员", "司机"):
                if position in q:
                    out["position"] = position
                    break
            if name:
                out["keyword"] = name
            m = re.search(r"姓([\u4e00-\u9fa5])", q)
            if m and "keyword" not in out:
                out["keyword"] = m.group(1)
        elif entity == "marks":
            if "告警" in q:
                out["kind"] = "alert"
            elif "信息" in q:
                out["kind"] = "info"
        if entity in self._DATE_FILTERS:
            out.update(self._window(q))
        return out

    _DATE_FILTERS = {"users", "marks", "attachments", "audit_logs"}

    def _window(self, q: str) -> dict[str, str]:
        """把「近半年 / 近 3 个月 / 本月 / 今年 / 12 月 1 日以后」翻成 created_from。"""
        today = date.today()
        if "今天" in q or "当日" in q:
            return {"created_from": today.isoformat()}
        m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:以后|之后|起)", q)
        if m:
            return {"created_from": date(today.year, int(m.group(1)), int(m.group(2))).isoformat()}
        m = re.search(r"近\s*(\d+)\s*(天|日)", q)
        if m:
            return {"created_from": (today - timedelta(days=int(m.group(1)))).isoformat()}
        m = re.search(r"近\s*(\d+)\s*(周|星期)", q)
        if m:
            return {"created_from": (today - timedelta(weeks=int(m.group(1)))).isoformat()}
        if "半年" in q:
            return {"created_from": _months_ago(today, 6)}
        m = re.search(r"近\s*(\d+)\s*个?月", q)
        if m:
            return {"created_from": _months_ago(today, int(m.group(1)))}
        if "本月" in q or "这个月" in q:
            return {"created_from": today.replace(day=1).isoformat()}
        if "今年" in q:
            return {"created_from": today.replace(month=1, day=1).isoformat()}
        return {}

    def _summarize(self, message: dict[str, Any]) -> str:
        try:
            payload = json.loads(message.get("content") or "{}")
        except json.JSONDecodeError:
            payload = {}
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return f"工具没有返回可读结果。{MOCK_MARK}"

        meta = data.get("meta") or {}
        label = meta.get("entityLabel") or meta.get("entity") or "数据"

        # describe_data 没有 rows，单独处理
        entities = data.get("entities")
        if isinstance(entities, dict) and entities:
            names = "、".join(info.get("label", key) for key, info in entities.items())
            metrics = sum(len(info.get("metrics") or {}) for info in entities.values())
            return f"可查 {len(entities)} 类数据：{names}，共 {metrics} 个指标。{MOCK_MARK}"

        rows = data.get("rows") or []
        columns = data.get("columns") or meta.get("columns") or []

        if not rows:
            return f"没有查到符合条件的{label}。{MOCK_MARK}"

        # run_readonly_sql：按列名逐条念，模型不会美化就用原列名
        if "rowCap" in meta and columns:
            head = f"查询返回 {data.get('row_count')} 行：" if len(rows) > 1 else "查询结果："
            body = "；".join(
                " / ".join(f"{c} {r.get(c)}" for c in columns[:4]) for r in rows[:6]
            )
            return f"{head}{body}。{MOCK_MARK}"

        # find_records：没有 columns，用 meta.fields 的顺序拼一行一条
        fields = list((meta.get("fields") or {}).keys())
        if not columns and fields:
            picked = fields[:3]
            head = f"共 {data.get('row_count')} 条{label}："
            body = "；".join(
                str(index + 1) + ") " + " / ".join(str(r.get(k)) for k in picked)
                for index, r in enumerate(rows[:10])
            )
            tail = MOCK_MARK
            if data.get("truncated") or len(rows) > 10:
                tail += "（仅列出前 10 条）"
            return f"{head}{body}。{tail}"

        if columns and len(rows) > 1 and columns[-1].endswith("_pct"):
            head = f"共 {data.get('row_count')} 组，合计占比 100%。"
            body = "；".join(
                f"{r.get(columns[0])} {r.get(columns[1])}（{r.get(columns[-1])}%）" for r in rows[:8]
            )
        elif len(rows) > 1:
            key = columns[0] if columns else None
            value = columns[1] if len(columns) > 1 else None
            if key and value:
                body = "；".join(f"{r.get(key)} {r.get(value)}" for r in rows[:8])
            else:
                body = f"返回 {data.get('row_count')} 行"
            head = f"{label}按条件统计如下："
        else:
            first = rows[0]
            metrics = meta.get("metrics") or {}
            pairs = [(k, v) for k, v in first.items() if k in metrics]
            if len(pairs) <= 1:
                value = pairs[0][1] if pairs else next(iter(first.values()))
                head, body = f"{label}共 {value}", ""
            else:
                head = f"{label}："
                body = "；".join(
                    f"{(metrics.get(k) or {}).get('label') or k} {v}" for k, v in pairs[:6]
                )

        # 时间序列常常被 rows[:8] 截掉尾巴，把最近几段补上，否则「趋势」看不全
        if len(rows) > 8 and columns and columns[0] in ("period",):
            tail_rows = rows[-3:]
            body += "；……最近：" + "、".join(
                f"{r.get(columns[0])} {r.get(columns[1])}" for r in tail_rows
            )

        tail = MOCK_MARK
        if data.get("truncated"):
            tail += "（结果可能被截断）"
        text = f"{head}{body}"
        if not text.endswith(("。", "）")):
            text += "。"
        return f"{text}{tail}"


def _months_ago(today: date, months: int) -> str:
    """只做「往前推 N 个月的同一天」，不追求月末对齐（查询下限，差一天无所谓）。"""
    month = today.month - months
    year = today.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(today.day, [31, 29 if year % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day).isoformat()


# ---------------------------------------------------------------- 工厂


def _usage(raw: dict[str, Any]) -> dict[str, int]:
    return {
        "promptTokens": int(raw.get("prompt_tokens") or 0),
        "completionTokens": int(raw.get("completion_tokens") or 0),
        "totalTokens": int(raw.get("total_tokens") or 0),
    }


def _read_error(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:
        return exc.reason or "未知错误"
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return body[:200]
    detail = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)[:200]
    return str(detail or body)[:200]


def get_provider() -> Provider:
    """有 Key 走真实模型，没 Key 自动降级到 mock —— 前端不需要知道这件事。"""
    if settings.llm_api_key.strip():
        return OpenAICompatProvider()
    return MockProvider()
