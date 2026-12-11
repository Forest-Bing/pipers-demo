"""写工具：只生成「变更单」，不落业务库。

工具描述里反复强调「不会立即生效」——模型很容易把 stage 当成 create 来回答，
说一句「已为你创建 3 个账号」就够了，管理员会以为真建好了。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.modules.ai.actions import user_actions
from app.modules.ai.registry import register
from app.modules.analytics.semantics import ENUMS

POSITION_ENUM = list(ENUMS["position"])
ROLE_ENUM = list(ENUMS["role"])


@register(
    name="stage_user_create",
    description=(
        "准备一批待新建的用户账号，生成变更单供管理员确认。**不会立即建号**：\n"
        "管理员在卡片上点「确认执行」后才真正写入，执行时每条账号的初始密码只显示一次。\n"
        "必须凑齐 name（姓名）、phone（11 位手机号）、position（岗位）；role 默认普通用户。\n"
        "调用后在回答里说明「已生成变更单，请在卡片上确认」，绝不要说已经创建好了。\n"
        "手机号已存在或信息不完整的条目会留在卡片上标红，其余照常可执行。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "users": {
                "type": "array",
                "minItems": 1,
                "maxItems": 50,
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "姓名"},
                        "phone": {
                            "type": "string",
                            "pattern": "^1\\d{10}$",
                            "description": "11 位手机号，作为登录账号",
                        },
                        "position": {
                            "type": "string",
                            "enum": POSITION_ENUM,
                            "description": "岗位",
                        },
                        "role": {
                            "type": "string",
                            "enum": ROLE_ENUM,
                            "description": "角色，默认 user（普通用户）；除非明确要求管理员",
                        },
                    },
                    "required": ["name", "phone", "position"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["users"],
        "additionalProperties": False,
    },
    read_only=False,
)
def stage_user_create(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    return user_actions.stage_create(db, args.get("users") or [])


@register(
    name="stage_user_change",
    description=(
        "按条件圈定一批用户，准备批量停用或启用，生成变更单供管理员确认。**不会立即改库**。\n"
        "filters 必须给出范围（position / status / role / keyword 至少一项），不允许对全表操作；\n"
        "patch.status 只能是 disabled（停用）或 active（启用）。\n"
        "用户说「删除用户」时用 status=disabled——系统不做物理删除，停用可恢复。\n"
        "服务端会按 filters 重新查人，不接受你直接给用户 id；命中超过 50 个会报错，需要收窄条件。\n"
        "自己、已是目标状态、系统唯一管理员会被标为不可执行。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "filters": {
                "type": "object",
                "description": "圈定范围，键必须是 users 支持的过滤项",
                "properties": {
                    "position": {"type": "string", "enum": POSITION_ENUM},
                    "status": {"type": "string", "enum": list(ENUMS["status"])},
                    "role": {"type": "string", "enum": ROLE_ENUM},
                    "keyword": {"type": "string", "description": "匹配姓名或手机号"},
                },
                "additionalProperties": False,
            },
            "patch": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["disabled", "active"],
                        "description": "disabled=停用，active=启用",
                    }
                },
                "required": ["status"],
                "additionalProperties": False,
            },
        },
        "required": ["filters", "patch"],
        "additionalProperties": False,
    },
    read_only=False,
)
def stage_user_change(db: Session, args: dict[str, Any]) -> dict[str, Any]:
    return user_actions.stage_change(db, args.get("filters") or {}, args.get("patch") or {})
