"""语义层：实体、指标、维度、枚举、过滤项的唯一事实来源。

三处共用这一份定义，保证「页面看到的数」与「AI 说的数」永远一致：
- app/services/analytics.py（聚合与检索的执行面）
- app/api/routes/admin.py（现有后台列表的过滤条件）
- app/modules/ai/tools（工具 JSON Schema 与 describe_data 的返回）

新增一个指标只要在这里加一条 MetricSpec，查询原语自动支持，无需改工具代码。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Numeric, case, cast, distinct, func, or_, select

from app.db.models import Attachment, AuditLog, Keypoint, Mark, Pipeline, User

# ---------------------------------------------------------------- 枚举字典

ENUMS: dict[str, dict[str, str]] = {
    "position": {
        "巡线工": "日常巡线执行人，标记的主要生产者",
        "段长": "所辖管段负责人",
        "现场代表": "现场施工协调与监督",
        "技术员": "技术支持与问题处置",
        "监控室值班员": "监控中心轮值，处理告警",
        "司机": "车辆保障",
    },
    "role": {"admin": "管理员，可进入后台", "user": "普通用户"},
    "status": {"active": "在册（可登录）", "disabled": "停用（不可登录）"},
    "mark_kind": {"alert": "警告类标记", "info": "信息类标记"},
    "keypoint_type": {"stake": "普通杆", "stake-test": "测试杆", "valve": "阀门"},
    "attachment_type": {"image": "现场照片", "audio": "现场录音"},
}


# ---------------------------------------------------------------- 规格定义


@dataclass(frozen=True)
class MetricSpec:
    """一个可聚合指标。builder 返回 SQLAlchemy 表达式，不接受任何外部输入。"""

    name: str
    label: str
    entity: str
    unit: str
    description: str
    builder: Callable[[], ColumnElement]
    needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class DimensionSpec:
    name: str
    label: str
    entity: str
    description: str
    builder: Callable[[], ColumnElement]
    needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilterSpec:
    name: str
    label: str
    description: str
    kind: str  # enum | text | date | uuid
    enum: str | None = None


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    attr: Any
    sensitive: bool = False


@dataclass(frozen=True)
class EntitySpec:
    name: str
    label: str
    description: str
    model: Any
    time_attr: Any
    filters: tuple[FilterSpec, ...]
    fields: tuple[FieldSpec, ...]
    keyword_attrs: tuple[Any, ...] = ()
    # 关键词过滤需要跨表时的自定义构造器；给 like 返回一个条件表达式
    keyword_builder: Callable[[str], ColumnElement] | None = None


def _n(col: Any) -> ColumnElement:
    return func.count(distinct(col))


def _n_if(cond: Any, col: Any) -> ColumnElement:
    """条件计数。用 CASE 而非 FILTER，兼容性更好。"""
    return func.count(distinct(case((cond, col))))


# ---------------------------------------------------------------- 实体


USERS = EntitySpec(
    name="users",
    label="用户",
    description="巡检系统账号，含职位、角色、状态与创建时间",
    model=User,
    time_attr=User.created_at,
    filters=(
        FilterSpec("status", "账号状态", "active=在册，disabled=停用", "enum", "status"),
        FilterSpec("position", "职位", "六类职位之一", "enum", "position"),
        FilterSpec("role", "角色", "admin / user", "enum", "role"),
        FilterSpec("keyword", "关键词", "匹配姓名或手机号", "text"),
        FilterSpec("created_from", "创建起始日", "含当天，YYYY-MM-DD", "date"),
        FilterSpec("created_to", "创建结束日", "含当天，YYYY-MM-DD", "date"),
        FilterSpec("id", "用户 ID", "精确匹配 UUID", "uuid"),
    ),
    fields=(
        FieldSpec("id", "ID", User.id),
        FieldSpec("name", "姓名", User.name),
        FieldSpec("phone", "手机号", User.phone, sensitive=True),
        FieldSpec("position", "职位", User.position),
        FieldSpec("role", "角色", User.role),
        FieldSpec("status", "状态", User.status),
        FieldSpec("createdAt", "创建时间", User.created_at),
        FieldSpec("createdById", "创建人 ID", User.created_by_id),
    ),
    keyword_attrs=(User.name, User.phone),
)

MARKS = EntitySpec(
    name="marks",
    label="标记",
    description="巡查现场提交的标记，分警告与信息两类，可带照片与录音",
    model=Mark,
    time_attr=Mark.created_at,
    filters=(
        FilterSpec("kind", "标记类型", "alert=警告，info=信息", "enum", "mark_kind"),
        FilterSpec("keyword", "关键词", "匹配标记描述", "text"),
        FilterSpec("created_from", "创建起始日", "含当天，YYYY-MM-DD", "date"),
        FilterSpec("created_to", "创建结束日", "含当天，YYYY-MM-DD", "date"),
        FilterSpec("created_by_id", "创建人 ID", "精确匹配 UUID", "uuid"),
        FilterSpec("keypoint_id", "关键点 ID", "精确匹配 UUID", "uuid"),
    ),
    fields=(
        FieldSpec("id", "ID", Mark.id),
        FieldSpec("kind", "类型", Mark.kind),
        FieldSpec("description", "描述", Mark.description),
        FieldSpec("lng", "经度", Mark.lng),
        FieldSpec("lat", "纬度", Mark.lat),
        FieldSpec("createdAt", "创建时间", Mark.created_at),
        FieldSpec("createdById", "创建人 ID", Mark.created_by_id),
        FieldSpec("keypointId", "关键点 ID", Mark.keypoint_id),
    ),
    keyword_attrs=(Mark.description,),
    # 与后台列表保持一致：描述、创建人姓名、关键点编号都能搜到
    keyword_builder=lambda like: or_(
        Mark.description.ilike(like),
        Mark.created_by_id.in_(select(User.id).where(User.name.ilike(like))),
        Mark.keypoint_id.in_(select(Keypoint.id).where(Keypoint.code.ilike(like))),
    ),
)

KEYPOINTS = EntitySpec(
    name="keypoints",
    label="关键点",
    description="管线沿线的杆、测试杆与阀门，带 GCJ-02 坐标",
    model=Keypoint,
    time_attr=Keypoint.id,  # 无创建时间，不使用时间粒度
    filters=(
        FilterSpec("type", "关键点类型", "stake / stake-test / valve", "enum", "keypoint_type"),
        FilterSpec("keyword", "关键词", "匹配编号或名称", "text"),
    ),
    fields=(
        FieldSpec("id", "ID", Keypoint.id),
        FieldSpec("code", "编号", Keypoint.code),
        FieldSpec("name", "名称", Keypoint.name),
        FieldSpec("type", "类型", Keypoint.type),
        FieldSpec("lng", "经度", Keypoint.lng),
        FieldSpec("lat", "纬度", Keypoint.lat),
    ),
    keyword_attrs=(Keypoint.code, Keypoint.name),
)

ATTACHMENTS = EntitySpec(
    name="attachments",
    label="附件",
    description="标记的照片与录音，记录大小与时长",
    model=Attachment,
    time_attr=Attachment.created_at,
    filters=(
        FilterSpec("type", "附件类型", "image / audio", "enum", "attachment_type"),
        FilterSpec("created_from", "创建起始日", "含当天，YYYY-MM-DD", "date"),
        FilterSpec("created_to", "创建结束日", "含当天，YYYY-MM-DD", "date"),
    ),
    fields=(
        FieldSpec("id", "ID", Attachment.id),
        FieldSpec("type", "类型", Attachment.type),
        FieldSpec("size", "字节数", Attachment.size),
        FieldSpec("duration", "时长（秒）", Attachment.duration),
        FieldSpec("createdAt", "创建时间", Attachment.created_at),
    ),
)

AUDIT_LOGS = EntitySpec(
    name="audit_logs",
    label="审计日志",
    description="后台写操作留痕：谁在什么时候对什么做了什么",
    model=AuditLog,
    time_attr=AuditLog.created_at,
    filters=(
        FilterSpec("action", "动作", "create / update / disable / enable / delete / reset_password", "text"),
        FilterSpec("target_type", "对象类型", "user / mark", "text"),
        FilterSpec("created_from", "起始日", "含当天", "date"),
        FilterSpec("created_to", "结束日", "含当天", "date"),
    ),
    fields=(
        FieldSpec("id", "ID", AuditLog.id),
        FieldSpec("action", "动作", AuditLog.action),
        FieldSpec("targetType", "对象类型", AuditLog.target_type),
        FieldSpec("targetId", "对象 ID", AuditLog.target_id),
        FieldSpec("detail", "详情", AuditLog.detail),
        FieldSpec("createdAt", "时间", AuditLog.created_at),
    ),
)

ENTITIES: dict[str, EntitySpec] = {
    e.name: e for e in (USERS, MARKS, KEYPOINTS, ATTACHMENTS, AUDIT_LOGS)
}


# ---------------------------------------------------------------- 指标


METRICS: dict[str, MetricSpec] = {
    m.name: m
    for m in (
        # —— 用户域
        MetricSpec("user_count", "用户总数", "users", "人", "所有账号数量", lambda: _n(User.id)),
        MetricSpec(
            "active_users", "在册用户数", "users", "人", "status=active 的账号数",
            lambda: _n_if(User.status == "active", User.id),
        ),
        MetricSpec(
            "disabled_users", "停用用户数", "users", "人", "status=disabled 的账号数",
            lambda: _n_if(User.status == "disabled", User.id),
        ),
        MetricSpec(
            "admin_users", "管理员数", "users", "人", "role=admin 的账号数",
            lambda: _n_if(User.role == "admin", User.id),
        ),
        MetricSpec(
            "new_users_this_month", "本月新增用户", "users", "人", "created_at 在本自然月内",
            lambda: _n_if(User.created_at >= func.date_trunc("month", func.now()), User.id),
        ),
        MetricSpec(
            "new_users_this_week", "本周新增用户", "users", "人", "created_at 在本自然周内",
            lambda: _n_if(User.created_at >= func.date_trunc("week", func.now()), User.id),
        ),
        MetricSpec(
            "users_with_marks", "有标记的用户数", "users", "人", "至少提交过 1 条标记的用户",
            lambda: _n_if(Mark.id.is_not(None), User.id),
            needs=("marks",),
        ),
        MetricSpec(
            "marks_per_user", "人均标记数", "users", "条/人", "标记总数 ÷ 提交过标记的用户数（保留两位）",
            lambda: func.round(
                cast(func.count(Mark.id), Numeric)
                / func.nullif(_n_if(Mark.id.is_not(None), User.id), 0),
                2,
            ),
            needs=("marks",),
        ),
        # —— 标记域
        MetricSpec("mark_count", "标记总数", "marks", "条", "所有标记数量", lambda: _n(Mark.id)),
        MetricSpec(
            "alert_marks", "警告标记数", "marks", "条", "kind=alert",
            lambda: _n_if(Mark.kind == "alert", Mark.id),
        ),
        MetricSpec(
            "info_marks", "信息标记数", "marks", "条", "kind=info",
            lambda: _n_if(Mark.kind == "info", Mark.id),
        ),
        MetricSpec(
            "marks_this_week", "本周标记数", "marks", "条", "created_at 在本自然周内",
            lambda: _n_if(Mark.created_at >= func.date_trunc("week", func.now()), Mark.id),
        ),
        MetricSpec(
            "marks_with_photos", "带照片的标记数", "marks", "条", "至少 1 个图片附件",
            lambda: _n_if(Attachment.id.is_not(None), Mark.id),
            needs=("attachments",),
        ),
        # —— 关键点域
        MetricSpec(
            "keypoint_count", "关键点总数", "keypoints", "个", "所有关键点",
            lambda: _n(Keypoint.id),
        ),
        MetricSpec(
            "stake_count", "普通杆数", "keypoints", "个", "type=stake",
            lambda: _n_if(Keypoint.type == "stake", Keypoint.id),
        ),
        MetricSpec(
            "test_stake_count", "测试杆数", "keypoints", "个", "type=stake-test",
            lambda: _n_if(Keypoint.type == "stake-test", Keypoint.id),
        ),
        MetricSpec(
            "valve_count", "阀门数", "keypoints", "个", "type=valve",
            lambda: _n_if(Keypoint.type == "valve", Keypoint.id),
        ),
        # —— 附件域
        MetricSpec(
            "attachment_count", "附件总数", "attachments", "个", "所有照片与录音",
            lambda: _n(Attachment.id),
        ),
        MetricSpec(
            "image_count", "照片数", "attachments", "个", "type=image",
            lambda: _n_if(Attachment.type == "image", Attachment.id),
        ),
        MetricSpec(
            "audio_count", "录音数", "attachments", "个", "type=audio",
            lambda: _n_if(Attachment.type == "audio", Attachment.id),
        ),
        # —— 审计域
        MetricSpec(
            "audit_count", "审计记录数", "audit_logs", "条", "所有操作留痕",
            lambda: _n(AuditLog.id),
        ),
    )
}


# ---------------------------------------------------------------- 维度


_DIMENSION_LIST: tuple[DimensionSpec, ...] = (
    DimensionSpec("position", "职位", "users", "六类职位", lambda: User.position),
    DimensionSpec("role", "角色", "users", "admin / user", lambda: User.role),
    DimensionSpec("status", "账号状态", "users", "在册 / 停用", lambda: User.status),
    DimensionSpec(
        "creator_position", "创建人职位", "marks", "标记提交人的职位",
        lambda: User.position, needs=("users",),
    ),
    DimensionSpec("kind", "标记类型", "marks", "警告 / 信息", lambda: Mark.kind),
    DimensionSpec(
        "keypoint_type", "关键点类型", "marks", "杆 / 测试杆 / 阀门",
        lambda: Keypoint.type, needs=("keypoints",),
    ),
    DimensionSpec("type", "关键点类型", "keypoints", "杆 / 测试杆 / 阀门", lambda: Keypoint.type),
    DimensionSpec(
        "pipeline_code", "管线编号", "keypoints", "所属管线",
        lambda: Pipeline.code, needs=("pipelines",),
    ),
    DimensionSpec("type", "附件类型", "attachments", "照片 / 录音", lambda: Attachment.type),
    DimensionSpec("action", "动作", "audit_logs", "操作类型", lambda: AuditLog.action),
    DimensionSpec(
        "target_type", "对象类型", "audit_logs", "user / mark",
        lambda: AuditLog.target_type,
    ),
)

# 维度按 (entity, name) 取：同名维度在不同实体下语义不同（如 type）
DIMENSIONS_BY_ENTITY: dict[tuple[str, str], DimensionSpec] = {
    (d.entity, d.name): d for d in _DIMENSION_LIST
}
