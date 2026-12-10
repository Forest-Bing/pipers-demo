"""建表 + 幂等灌种子。

用法：
    uv run python scripts/seed.py          # 有数据则跳过
    uv run python scripts/seed.py --force  # 清空业务表后重建（不动 demo_user）

种子规模（plan 决策 14）：53 用户 / 1 管线 / 20 关键点 / 7 标记 / 8 审计。
"""

from __future__ import annotations

import math
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bcrypt
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import Attachment, AuditLog, Keypoint, Mark, Pipeline, User
from app.db.session import SessionLocal, engine

# ---------------------------------------------------------------- 常量

PIPELINE_PATH: list[list[float]] = [
    [117.1462, 36.7864],
    [117.1284, 36.7418],
    [117.1023, 36.7052],
    [117.0781, 36.6812],
    [117.0584, 36.6586],
    [117.0402, 36.6322],
    [117.0186, 36.6046],
    [116.9974, 36.5782],
    [116.9812, 36.5486],
    [116.9668, 36.5168],
]

ADMIN_PHONE = "13900001001"
ADMIN_PASSWORD = "admin123"
USER_PASSWORD = "123456"

NAMES = [
    "李国强", "张建国", "王志强", "刘海涛", "陈立新", "杨春林", "赵德海", "孙建军",
    "周文斌", "吴明辉", "孙德胜", "冯少军", "陈永刚", "褚国平", "卫红兵", "蒋伟民",
    "沈立军", "韩振华", "杨志刚", "朱建平", "秦学军", "尤海峰", "许建东", "何文军",
    "吕新国", "施立新", "张宏伟", "孔祥军", "曹志远", "严国庆", "华建波", "金晓东",
    "魏海军", "陶立群", "姜文涛", "戚永利", "谢建强", "邹德彬", "喻志刚", "柏长林",
    "水建明", "窦立勇", "章洪波", "云海涛", "苏建国", "潘志勇", "葛文军", "奚建平",
    "范国栋", "彭卫东", "郎永强", "鲁建新", "韦家明",
]

POSITION_CYCLE = [
    "巡线工", "巡线工", "巡线工", "段长", "巡线工", "现场代表", "巡线工", "技术员",
    "巡线工", "监控室值班员", "巡线工", "司机", "巡线工", "巡线工", "现场代表",
    "巡线工", "技术员", "巡线工", "巡线工", "监控室值班员",
]

DISABLED_INDEXES = {6, 19, 25, 33, 41}

# 20 个关键点：8 加密桩 / 7 智能测试桩 / 5 阀室（plan 决策 14）
KP_TYPES = (
    ["stake", "stake", "stake-test", "valve"]
    + ["stake", "stake-test", "stake", "valve"]
    + ["stake", "stake", "stake-test", "valve"]
    + ["stake", "stake-test", "stake", "valve"]
    + ["stake-test", "stake-test", "stake-test", "valve"]
)
T_FROM, T_TO = 0.42, 0.57

MARKS = [
    ("alert", "第三方施工机械在管线正上方作业，未办理交叉手续，已现场叫停并上报段长。", 2),
    ("info", "加密桩桩体轻微倾斜，标识漆脱落，已拍照留档，待下次集中整改。", 6),
    ("alert", "阀室围墙外发现取土痕迹，距管道约 8 米，已设置警示带并通知属地。", 9),
    ("info", "沿线水保设施完好，排水沟通畅，无积水冲刷。", 11),
    ("info", "测试桩采集数据正常，电位 -0.95V，在保护范围内。", 14),
    ("alert", "管道上方有重型车辆碾压痕迹，地面出现细裂纹，需尽快探伤复核。", 16),
    ("info", "巡线便道被农户临时占用堆放秸秆，已沟通清理完毕。", 18),
]

AUDITS = [
    ("create", "mark", "新建标记：第三方施工机械作业"),
    ("create", "mark", "新建标记：加密桩倾斜"),
    ("update", "user", "重置密码：王志强"),
    ("login", "user", "登录成功"),
    ("create", "mark", "新建标记：阀室外取土"),
    ("disable", "user", "停用账号：陈立新"),
    ("delete", "mark", "删除重复上报的标记"),
    ("login", "user", "登录成功"),
]


# ---------------------------------------------------------------- 几何

def _dist(a: list[float], b: list[float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def point_at(path: list[list[float]], t: float) -> tuple[float, float]:
    """按累计长度取管线上的点（t∈[0,1]）。"""
    segs = [_dist(a, b) for a, b in zip(path, path[1:])]
    target, acc = t * sum(segs), 0.0
    for (a, b), seg in zip(zip(path, path[1:]), segs):
        if acc + seg >= target:
            r = 0.0 if seg == 0 else (target - acc) / seg
            return a[0] + (b[0] - a[0]) * r, a[1] + (b[1] - a[1]) * r
        acc += seg
    return path[-1][0], path[-1][1]


def offset_meters(lng: float, lat: float, dx: float, dy: float) -> tuple[float, float]:
    """GCJ-02 平面近似偏移（米），本地演示足够。"""
    dlat = dy / 111_320
    dlng = dx / (111_320 * math.cos(math.radians(lat)))
    return lng + dlng, lat + dlat


# ---------------------------------------------------------------- 种子

def build_users(db: Session) -> list[User]:
    admin_hash = bcrypt.hashpw(ADMIN_PASSWORD.encode(), bcrypt.gensalt(rounds=10)).decode()
    user_hash = bcrypt.hashpw(USER_PASSWORD.encode(), bcrypt.gensalt(rounds=10)).decode()
    now = datetime.now().astimezone()

    users: list[User] = []
    for i, name in enumerate(NAMES):
        phone = ADMIN_PHONE if i == 0 else "13800006027" if i == 1 else f"138{53100000 + i * 131}"
        if i >= len(NAMES) - 6:  # 本月新增 6 个
            created = now - timedelta(days=len(NAMES) - i)
        else:
            created = now - timedelta(days=180 + i * 7)
        users.append(
            User(
                name=name,
                phone=phone,
                password_hash=admin_hash if i == 0 else user_hash,
                position="段长" if i == 0 else POSITION_CYCLE[i % len(POSITION_CYCLE)],
                role="admin" if i == 0 else "user",
                status="disabled" if i in DISABLED_INDEXES else "active",
                created_by_id=None,
                created_at=created,
            )
        )

    db.add_all(users)
    db.flush()
    for user in users[1:]:
        user.created_by_id = users[0].id
    db.flush()
    return users


def build_keypoints(db: Session, pipeline: Pipeline) -> list[Keypoint]:
    rnd = random.Random(20261211)
    keypoints: list[Keypoint] = []
    valves = 0

    for i, kp_type in enumerate(KP_TYPES):
        t = T_FROM + (T_TO - T_FROM) * i / (len(KP_TYPES) - 1)
        lng, lat = point_at(PIPELINE_PATH, t)
        lng, lat = offset_meters(lng, lat, (rnd.random() - 0.5) * 56, (rnd.random() - 0.5) * 56)
        seq = 1101 + i
        if kp_type == "valve":
            valves += 1
            name = f"{5 + valves}# 阀室"
        elif kp_type == "stake-test":
            name = f"智能测试桩 {seq}"
        else:
            name = f"加密桩 {seq}"
        keypoints.append(
            Keypoint(
                type=kp_type,
                code=f"SD-ZED-{seq}",
                name=name,
                lng=lng,
                lat=lat,
                pipeline_id=pipeline.id,
            )
        )

    db.add_all(keypoints)
    db.flush()
    return keypoints


def build_marks(db: Session, users: list[User], keypoints: list[Keypoint]) -> list[Mark]:
    workers = [u for u in users if u.role == "user" and u.status == "active"]
    now = datetime.now().astimezone()
    marks: list[Mark] = []

    for i, (kind, description, kp_index) in enumerate(MARKS):
        kp = keypoints[kp_index % len(keypoints)]
        lng, lat = offset_meters(kp.lng, kp.lat, 6 - i, 4 - i * 0.5)
        marks.append(
            Mark(
                kind=kind,
                lng=lng,
                lat=lat,
                description=description,
                keypoint_id=kp.id,
                created_by_id=workers[i % len(workers)].id,
                created_at=now - timedelta(hours=i * 5 + 2),
            )
        )

    db.add_all(marks)
    db.flush()
    return marks


def build_audits(db: Session, users: list[User], marks: list[Mark]) -> None:
    admin = users[0]
    now = datetime.now().astimezone()
    rows: list[AuditLog] = []

    for i, (action, target_type, detail) in enumerate(AUDITS):
        if target_type == "mark":
            target_id = str(marks[i % len(marks)].id)
        else:
            target_id = str(users[(i + 1) % len(users)].id)
        rows.append(
            AuditLog(
                actor_id=admin.id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                detail=detail,
                created_at=now - timedelta(hours=i * 3 + 1),
            )
        )

    db.add_all(rows)


def purge(db: Session) -> None:
    # 只清业务表，保留 demo_user
    db.execute(delete(Attachment))
    db.execute(delete(Mark))
    db.execute(delete(AuditLog))
    db.execute(delete(Keypoint))
    db.execute(delete(Pipeline))
    db.execute(delete(User))
    db.commit()


def main() -> None:
    force = "--force" in sys.argv
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        existing = db.scalar(select(func.count()).select_from(User)) or 0
        if existing and not force:
            print(f"users 已有 {existing} 条，跳过。需要重建请加 --force")
            return
        if existing:
            purge(db)
            print("已清空业务表（--force）")

        pipeline = Pipeline(
            code="ZED-SD-01",
            name="中俄东线 · 济南—泰安段",
            company="国家管网山东公司",
            path=PIPELINE_PATH,
        )
        db.add(pipeline)
        db.flush()

        users = build_users(db)
        keypoints = build_keypoints(db, pipeline)
        marks = build_marks(db, users, keypoints)
        build_audits(db, users, marks)
        db.commit()

        print(
            "seed 完成："
            f"users={len(users)} pipeline=1 keypoints={len(keypoints)} "
            f"marks={len(marks)} audits={len(AUDITS)}"
        )
        print(f"管理员 {ADMIN_PHONE} / {ADMIN_PASSWORD}；普通用户密码 {USER_PASSWORD}")


if __name__ == "__main__":
    main()
