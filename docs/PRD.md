# 国家管网管道巡检标记系统 · 需求文档

| 项 | 内容 |
| --- | --- |
| 版本 | v1.3 |
| 日期 | 2026-12-11 |
| 状态 | 已确认（基于 20 项决策 D1–D20；v1.3 按 `docs/backend-plan.md` v1.4 回写 M1–M11） |
| 定位 | 本机演示 / 试点原型，**不直接承载真实生产数据** |
| 变更 | v1.3：部署形态取消——前后端均在本机运行，数据库迁至 **阿里云 RDS PostgreSQL 18（Serverless）** 并**去 PostGIS**；坐标系统一 **GCJ-02**；媒体改为 **multipart 直传后端 + 本地磁盘**；认证简化为 `login + me`；接口统一 `/api` 前缀；后端不做聚合。v1.2 的 Vercel + Neon 方案整体作废（保留于 D12/D13） |

> 文中标记 ⚠️ 的条目为**已知限制或风险**，不是待办事项。

---

## 1. 项目目标与范围

为管道部门提供"地图 + 现场标记"工具：巡线人员在管道沿线记录隐患与普通信息，管理员维护人员台账。

### 1.1 本期做（v1）

- 高德地图展示：管道线、关键点（加密桩 / 智能测试桩 / 阀室）、标记点、用户当前位置
- 现场添加标记：三种落点、两类标记、文字 + 最多 9 张照片 + 最多 1 段录音（真上传）
- 管理员后台：账号管理、标记列表（分页 / 筛选 / 搜索）与删除、审计日志查看

### 1.2 本期不做（明确排除）

| 不做 | 原因 |
| --- | --- |
| 警告处置流程（认领 / 核实 / 消除） | 决策 D1：警告与普通信息仅作类型区分，无生命周期 |
| 片区 / 管段级数据隔离 | 决策 D7：所有普通用户可见范围一致 |
| 统计报表、数据导出 | 需求未提出 |
| 离线地图、PWA | 高德不提供免费离线瓦片，成本远超其他模块 |
| 消息推送、站内通知 | 需求未提出 |
| 视频附件 | 需求未提出 |
| **任何部署形态**（Docker / compose / nginx / systemd / Caddy / 云主机 / 域名 / 备案 / HTTPS） | 决策 D17：只在本机跑，不产任何部署件 |
| CORS 配置 | 决策 D20：前端经 Vite 代理访问后端，浏览器视角同源 |
| 预签名上传 / STS / COS SDK / 多驱动切换 | 决策 D16：上传收敛为一个 multipart 接口 |
| Excel / CSV 台账导入接口 | 决策 13：台账只由 `scripts/seed.py` 灌入 |
| 关键点 500–5000 条的后端聚合 | 决策 16 / M8：聚合在前端 `MapOverlay` 网格完成 |
| 弱网 IndexedDB 草稿队列 | 决策 13：本轮不做，失败直接报错并保留表单 |

---

## 2. 用户与权限

### 2.1 角色

| 角色 | 登录方式 | 权限边界 |
| --- | --- | --- |
| 普通用户 | 手机号 + 密码 | 查看地图、创建标记、编辑/删除**自己创建的**标记。**不能自行注册** |
| 管理员 | 手机号 + 密码 | 用户管理、标记列表查看与删除、审计日志查看。**无地图写入权限**（决策 D5），是纯后台角色 |

### 2.2 普通用户字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| 姓名 | 文本 | 是 | `varchar(50)` |
| 职位 | 枚举 | 是 | 巡线工 / 段长 / 现场代表 / 技术员 / 监控室值班员 / 司机（存中文原值） |
| 手机号码 | 文本 | 是 | 11 位，**唯一，作为登录名** |

### 2.3 账号规则

- 所有账号必须由管理员在后台创建，系统不提供任何注册入口
- 初始密码由管理员建号时直接指定（≥6 位），不强制首次登录修改（决策 D6）
- 账号只能**停用**（`status=disabled`），不能物理删除（保留历史标记的 `created_by` 引用完整性）
- 管理员可重置任意用户密码；忘记密码只能走管理员重置
- ⚠️ 管理员不能停用、删除或降级自己，防止锁死唯一管理员账号（`PATCH /api/admin/users/{id}` 返回 409）
- ⚠️ **安全基线刻意从简**：无登录失败锁定、无强制改密、token 存 localStorage（7 天，无 refresh）。因此 `audit_logs` 只能证明"某账号执行了某操作"，不能证明是本人操作
- **种子演示账号（M11，密码明文写在文档里，仅本机演示用）**：
  - 管理员 `13900001001 / admin123`
  - 普通用户 `13800006027 / 123456`（其余 51 名普通用户统一密码 `123456`）
  - 5 个账号预置为 `disabled`，用于验证"停用账号登录返回 403"

---

## 3. 功能需求

### 3.1 地图主界面（用户端）

| 需求项 | 规则 |
| --- | --- |
| 底图 | 高德地图 JS API，需 **Web 端（JS API）Key** + **安全密钥 jscode** |
| 图层 | ① 管道线 ② 关键点 ③ 标记 ④ 用户当前位置 |
| 当前位置 | 浏览器 Geolocation API；本机 `localhost` / 局域网 IP 下浏览器视为安全上下文可授权；需用户授权 |
| 数据拉取 | 前端传当前视野 `bbox` + `zoom`，后端只返回该范围数据（决策 D7） |
| 缩放过远 | `zoom < 12` 时后端直接返回 **413** 与提示文案，前端弹"请放大地图查看"（决策 7 / M8） |
| 单次上限 | 后端单次最多返回 **500** 条标记，超出按 `created_at` 倒序截断 |
| 关键点渲染 | **后端不聚合**，一次返回全量关键点（种子 20 条）；聚合由前端 `MapOverlay` 按屏幕网格完成，放大到 `KEYPOINT_ZOOM` 门槛才渲染独立图标（决策 16 / M8） |
| 标记视觉 | 仅两种：**警告（红）** / **普通信息（蓝）**。不分严重程度，无筛选项（决策 D4） |

### 3.2 添加标记

**落点方式（三种，需求原文）**

| 落点 | 交互 | 存储 |
| --- | --- | --- |
| 当前位置 | 一键使用 GPS 坐标 | `lng/lat` = 当前定位 |
| 任意位置 | 长按地图拾取坐标 | `lng/lat` = 拾取点 |
| 关键点 | 从预存台账中选择 | `lng/lat` 继承台账坐标，同时写 `keypoint_id` |

**标记内容**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 类型 `kind` | 是 | `alert`（警告）/ `info`（普通信息） |
| 文字描述 | 是 | 警告和普通信息都可填，不能为空 |
| 照片 | 否 | 最多 9 张，类型与两类标记无差别（决策 D3） |
| 录音 | 否 | 最多 1 段，≤ 60 秒 |

**采集与上传（决策 D11 + D16 + M7）**

1. 拍照：`<input type="file" accept="image/*" capture="environment">`，或相册选图
2. 录音：`MediaRecorder`，webm/opus，超 60 秒自动停止；`MediaRecorder` 不可用时降级为"录音不可用"，不阻塞提交
3. 前端压缩：canvas 长边压至 1280px、质量 0.7，目标 ≤200KB/张；压缩后仍 >1MB 则二次降质（q0.5）重试一次
4. 上传：逐张 `POST /api/uploads`（multipart：`file` + `type=image|audio`）→ 后端落 `backend/uploads/` → 返回**相对路径** `/api/uploads/<key>`
5. 应用层大小校验：单图 ≤ **1MB**、单录音 ≤ **5MB**；超限返回 413。**前端不生成缩略图，后端也不生成**（决策 8）
6. 媒体提交：创建标记时把图片相对路径数组与录音信息随 `POST /api/marks` 一起提交

**弱网处理（本轮不做草稿队列）**

- 上传或提交失败 → 直接抛出 `ApiError`，前端 toast 报错并保留已填内容，由用户手动重试
- ⚠️ 不做 IndexedDB 草稿、不做后台自动补传（决策 13 / D19 的取舍：先把单条链路跑通）

### 3.3 标记编辑与删除

- 创建者和管理员可编辑**文字描述**、**追加**照片和录音（不能替换/删除他人已上传的附件）
- 删除为**硬删除**（决策 D2），权限：
  - 创建者可删除自己创建的标记
  - 管理员可删除任何标记
- 删除动作必须级联：删 `attachments` 记录（FK `ON DELETE CASCADE`）→ 删除 `backend/uploads/` 下对应文件 → 写入 `audit_logs`
- 所有编辑 / 删除行为都写入 `audit_logs`（数据库不留痕，日志是唯一追溯手段）

### 3.4 管理后台

| 模块 | 功能 |
| --- | --- |
| 用户管理 | **服务端分页**、搜索（姓名 / 手机号）、按职位与状态筛选、新增、编辑姓名·手机号·职位、重置密码、停用/启用 |
| 标记管理 | **服务端分页**（时间倒序，可按类型筛选、按描述/创建人/关键点编号 keyword 搜索）、详情（文字 + 图片 + 播放录音）、删除 |
| 审计日志 | 分页列表（时间倒序），字段：操作人、动作、对象类型、对象 ID、摘要、时间 |
| 无地图页 | 管理员不进入地图界面（决策 D5） |

⚠️ 因 D2 已授予管理员删除标记的权限，标记列表是其唯一入口，必须实现。

---

## 4. 数据模型

PostgreSQL（阿里云 RDS **18.x Serverless**，库 `db_postgresql`）。**不使用 PostGIS，不开启任何扩展**（决策 D14）。

建表方式：SQLAlchemy `Base.metadata.create_all`（决策 6），另有不引入 alembic 的幂等种子脚本。⚠️ `create_all` 只建表不建库，RDS 侧库已存在，直接用。

### 4.1 表结构

**`users`**

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | uuid | PK |
| name | varchar(50) | not null |
| phone | varchar(11) | unique, not null |
| password_hash | varchar(100) | not null（bcrypt，60 字符） |
| position | varchar(20) | not null（枚举值见 2.2，存中文原值） |
| role | varchar(10) | not null，`admin` / `user` |
| status | varchar(10) | not null，`active` / `disabled` |
| created_by_id | uuid | FK users.id `ON DELETE SET NULL`，可空 |
| created_at | timestamptz | default now() |

**`pipelines`**（多管段设计，单段场景退化为 1 条记录）

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | uuid | PK |
| code | varchar(30) | unique |
| name | varchar(80) | |
| company | varchar(80) | 可空，展示用 |
| path | **jsonb** | not null，顶点串 `[[lng,lat], ...]`，**GCJ-02**（M1） |

> M1：原 `geom geometry(LineString,4326)` 作废。唯一消费者是高德前端，后端从不做几何运算，存顶点串即可。

**`keypoints`**（预存资产台账，决策 D8）

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | uuid | PK |
| type | varchar(12) | not null：`stake`（加密桩）/ `stake-test`（智能测试桩）/ `valve`（阀室） |
| code | varchar(30) | unique，如 `SD-ZED-1101` |
| name | varchar(60) | |
| lng | double precision | not null |
| lat | double precision | not null |
| pipeline_id | uuid | FK pipelines.id `ON DELETE SET NULL`，可空 |

**`marks`**

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | uuid | PK |
| kind | varchar(10) | not null，`alert` / `info` |
| lng | double precision | not null |
| lat | double precision | not null |
| description | text | not null |
| keypoint_id | uuid | FK keypoints.id `ON DELETE SET NULL`，可空 |
| created_by_id | uuid | FK users.id，not null |
| created_at | timestamptz | default now() |
| updated_at | timestamptz | 可空 |

**`attachments`**

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | uuid | PK |
| mark_id | uuid | FK marks.id **ON DELETE CASCADE** |
| type | varchar(10) | `image` / `audio` |
| url | varchar(300) | not null，**相对路径** `/api/uploads/<key>` |
| thumb_url | varchar(300) | 可空。⚠️ **本轮留字段不用**，不生成缩略图（决策 8） |
| size | integer | 字节 |
| duration | integer | 音频秒数，图片为 null |
| created_at | timestamptz | default now() |

**`audit_logs`**

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| id | bigserial（Identity） | PK |
| actor_id | uuid | FK users.id `ON DELETE SET NULL`，可空 |
| action | varchar(20) | `create` / `update` / `delete` / `login` / `reset_password` / `disable` / `enable` |
| target_type | varchar(20) | `mark` / `user` / `keypoint` |
| target_id | varchar(50) | |
| detail | **varchar(500)** | 变更摘要文本（M4） |
| created_at | timestamptz | default now() |

> M4：原 `jsonb`（快照 + 变更摘要）降级为 `varchar(500)` 摘要文本。试点不需要 diff 快照。

### 4.2 索引

- `pipelines(code)` —— unique 索引（M2）
- `keypoints(lat, lng)` 复合 btree —— bbox 查询用
- `keypoints(type)`
- `marks(lat, lng)` 复合 btree —— bbox 查询用
- `marks(created_at)`
- `marks(created_by_id)`
- `attachments(mark_id)`
- `audit_logs(created_at)`

> M2：**删除** `pipelines` 上的 GiST 索引（无 PostGIS / 无几何列）。bbox 不再走空间索引，改走 `(lat,lng)` 双列复合 btree（决策 4）。

### 4.3 坐标系约定（重要）

- **全链路统一 GCJ-02**（高德坐标系），不做 WGS-84 ↔ GCJ-02 往返转换（M3 / D15）
- 手机 GPS、台账坐标、标记坐标、管线顶点串一律按 GCJ-02 入库
- 前端直接渲染，不再做坐标转换
- ⚠️ 若甲方台账原始数据是 WGS-84，必须在 **seed 之前一次性转换**为 GCJ-02；漏转会让整张地图偏移 100–600 米，且因为只转一次，事后极难定位
- 不做转换的实现理由：转两次只会多一类偏移 bug，且后端没有坐标运算需求

---

## 5. 接口清单

> **前缀说明（M5）**：后端 FastAPI 统一挂 `include_router(prefix="/api")`，所有路由**自带 `/api` 前缀**。
> 前端 `vite.config.ts` 把 `/api` 代理到 `127.0.0.1:8210` 且**不 rewrite**，所以后端必须自己带前缀；挂错的表现是前端全 404。
> **不配 CORSMiddleware**（D20）：浏览器视角同源。
> **错误体**统一 FastAPI 默认 `{"detail": "..."}`，不自造 `{code,message,data}` 信封；前端 `http.ts` 映射为 `ApiError(status, detail)`。

### 5.1 认证（决策 D18）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/auth/login` | `{phone, password}` → `{token, user}`；**401** 手机号或密码错误 / **403** 账号已停用 |
| GET | `/api/auth/me` | Bearer → `user`；无 token **401**，token 失效 **401** |

> M5：**删除** `/auth/logout`、`/auth/password`。认证只有 `login` + `me`；退出登录 = 前端清 localStorage。
> Token：JWT HS256，payload 仅 `sub / role / exp`，有效期 7 天，无 refresh（决策 7）。

### 5.2 地图数据（需登录）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/pipelines` | `Pipeline[]`（全量，数量少） |
| GET | `/api/keypoints?type=` | `Keypoint[]`（全量 20 条，`type=all` 或不传即全量；前端本地筛选） |
| GET | `/api/marks?bbox=&zoom=&kind=` | `Mark[]`；`zoom<12` → **413** `{detail}`；上限 **500** 条，`created_at` 倒序 |
| GET | `/api/marks/{id}` | 单条，含附件；不存在 **404** |

`bbox` 格式：`minLng,minLat,maxLng,maxLat`（逗号分隔，GCJ-02）。

### 5.3 媒体与标记写入（需登录）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/uploads` | multipart `file` + `type=image\|audio` → `{url}`，`url` 形如 `/api/uploads/20261211-xxxx.jpg`（**相对路径**，电脑与手机同源可用） |
| POST | `/api/marks` | `photos: string[]` + `audio?: {url,duration,size}` |
| PATCH | `/api/marks/{id}` | 仅描述 / 追加附件；创建者或管理员 |
| DELETE | `/api/marks/{id}` | 硬删除 + 级联附件 + 删磁盘文件 + 审计 |
| GET | `/api/uploads/{key}` | StaticFiles 托管，**无需鉴权**（key 为随机串，不可枚举） |

> M5：**删除** `/marks/upload-token`。上传只有 `POST /api/uploads` 一条路（D16），不引 STS / 预签名 / COS SDK。

### 5.4 管理端（需 admin）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/admin/users?page&pageSize&keyword&position&status` | 真分页；keyword 匹配姓名或手机号 |
| POST | `/api/admin/users` | 手机号唯一（**409**）、密码 ≥6（**422**） |
| PATCH | `/api/admin/users/{id}` | **不能停用/降级自己** → **409** |
| POST | `/api/admin/users/{id}/reset-password` | 返回新密码（仅此次可见） |
| GET | `/api/admin/marks?page&pageSize&kind&keyword` | 时间倒序；keyword 匹配描述 / 创建人 / 关键点编号 |
| GET | `/api/admin/audit-logs?page&pageSize` | 时间倒序 |
| GET | `/api/health` | **无鉴权**，探活 + 数据库连通；db 不通返回 503 |

> M5：**删除** `/admin/keypoints/import`、`/admin/pipelines/import`（决策 13：台账只走 seed 脚本）。
> 错误码约定：401 未登录/凭证错误、403 无权限/已停用、404 不存在、409 冲突（手机号重复、停用自己）、413 超限（zoom 过低、文件过大）、422 入参不合法。

分页出参统一 `{items, total, page, pageSize}`（`shared/pagination.py` 的 `Page[T]`），`pageSize` 上限夹到 100。

---

## 6. 技术方案

| 层 | 选型 | 关键约束 |
| --- | --- | --- |
| 前端 | React 19 + Vite + TypeScript（仓库已有骨架） | **本机 `npm run dev`（5173）**；移动端优先；`VITE_API_BASE` 必须留空，走 Vite 代理 |
| 后端 | **FastAPI + uvicorn**，Python 3.12，包管理 **uv** | 只绑 `127.0.0.1`，端口 **8210**，路由挂 `/api`；不装 alembic / asyncpg / passlib |
| 数据库 | **阿里云 RDS PostgreSQL 18（Serverless，华东1 杭州）** | 实例 `rm-cn-hdn524ny700012`，库 `db_postgresql`；**不用 PostGIS**；保留 Serverless 自动暂停 |
| 对象存储 | **无**（腾讯云 COS 未开通） | 本地磁盘 `backend/uploads/`，FastAPI `StaticFiles` 托管 `/api/uploads` |
| 地图 | 高德地图 JS API | 需 Web 端 Key + jscode；全链路 GCJ-02 |

> M6：原「Vercel 单项目 + Neon」整体作废。前后端都在本机，只有数据库在云上，**不部署、不配 HTTPS、不配 CORS、不产任何部署件**。

### 6.1 视觉风格：苹果风 + Liquid Glass

- 系统字体：`-apple-system, "PingFang SC", "Helvetica Neue"`
- 玻璃面板：`background: rgba(255,255,255,.55)` + `backdrop-filter: blur(20px) saturate(180%)` + `1px` 内描边高光 + 大圆角（20–28px）
- 层级：地图全屏 → 悬浮玻璃卡片（底部信息面板、顶部搜索）→ 弹层
- 动效：`cubic-bezier(.32,.72,0,1)`，时长 240–320ms，只做位移/透明度，不做弹跳
- ⚠️ `backdrop-filter` 在中低端安卓机上有掉帧风险，需提供 `prefers-reduced-transparency` 降级为纯色半透明

### 6.2 运行拓扑（本机 + 云上数据库）

```
                     ┌─ Vite dev server (127.0.0.1:5173)
浏览器 ──同源请求──► │      ├─ 静态资源 / HMR
                     │      └─ /api/*  ──代理（不 rewrite）──► uvicorn (127.0.0.1:8210)
                     │                                            ├─ /api/uploads/* → StaticFiles → backend/uploads/
                     │                                            └─ 业务路由（自带 /api 前缀）
                     ├─ 高德 JS API（公网）
                     └──────────────────────────────────────────► 阿里云 RDS PostgreSQL 18（公网串，杭州）
```

- 浏览器只认 5173 一个源，`/api` 由 Vite 转发 → **不存在 CORS 问题，故不配 CORSMiddleware**
- 媒体 `url` 是相对路径 `/api/uploads/<key>`，同样走 Vite 代理，因此电脑与手机（`http://<局域网IP>:5173`）都能显示
- ⚠️ 一旦把 `VITE_API_BASE` 填成 `http://127.0.0.1:8210`，手机端图片会全裂——必须留空
- 后端只绑 `127.0.0.1`；手机调试时只有前端需要 `--host`，图片靠代理转发，无需后端监听 `0.0.0.0`

### 6.3 项目结构与构建配置

```
<仓库根>
├── backend/
│   ├── .env                     # 本机配置（git 忽略）；.env.example 是模板
│   ├── pyproject.toml           # uv 管理依赖
│   ├── uv.lock
│   ├── uploads/                 # 本地媒体落盘（git 忽略）
│   ├── app/
│   │   ├── main.py              # create_app / 挂 /api / StaticFiles / 异常处理
│   │   ├── core/                # config / security / lifespan / logging
│   │   ├── db/                  # base（命名约定）/ session（pool_pre_ping）/ models（6 表）
│   │   ├── api/                 # router / dependencies / routes（auth, map_data, marks, uploads, admin, health）
│   │   ├── schemas/             # pydantic 出入参（camelCase，对齐前端类型）
│   │   ├── services/            # storage（Protocol + Local）/ audit
│   │   └── shared/              # exceptions（ApiError→{detail}）/ pagination（Page[T]）
│   ├── scripts/seed.py          # 建表 + 幂等灌种子
│   └── dev.bat                  # 一键启动后端
├── frontend/                    # React + Vite（唯一数据接缝 src/lib/api/index.ts）
├── docs/                        # PRD / 计划 / 交接包 / UI 说明
├── dev.bat                      # 根目录一键启动
└── README.dev.md                # 三步启动说明
```

| 配置项 | 值 |
| --- | --- |
| 后端启动 | `uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8210` |
| 依赖安装 | `uv sync`；加包一律 `uv add <pkg>`（不要 pip，会写脏 `uv.lock`） |
| 前端启动 | `npm run dev`（5173）；手机调试 `npm run dev -- --host` |
| 手机访问 | `http://<本机局域网IP>:5173`（同 WiFi） |

**实现要点**

- 端口固定 **8210**：Windows WinNAT 把 7998–8097 列为保留区间，uvicorn 绑 8000 会直接 `WinError 10013`
- `.env` 关键变量：`DATABASE_URL / JWT_SECRET / JWT_EXPIRE_MINUTES / UPLOAD_DIR / MAX_IMAGE_MB / MAX_AUDIO_MB`；密码含 `@ : / ? # %` 时需 URL 编码
- 连接池 `pool_pre_ping=True`、`pool_size=5`，`lifespan` 启动时预热一次 `SELECT 1`，把 Serverless 唤醒（3–8s）挡在启动阶段
- 上传目录用绝对路径锚到 `backend/`，不随启动 cwd 漂移

### 6.4 本机运行与容量约束（原 Vercel 配额表作废）

M7 / D17：原 §6.4 的「4.5MB body / 10s 超时 / 250MB 包体积 / Hobby 配额 / 部署步骤」全部**删除**，改为应用层自带约束：

| 项 | 约束 | 说明 |
| --- | --- | --- |
| 单图大小 | ≤ **1MB** | 前端 canvas 压缩后再传；超限后端 413 |
| 单录音大小 | ≤ **5MB**，时长 ≤ **60s** | 前端 `MediaRecorder` 到点自动停 |
| 单标记附件 | ≤ 9 图 + 1 录音 | 决策 D3 |
| 单次标记返回 | ≤ **500** 条 | 决策 7 |
| 上传存储 | 本地磁盘 `backend/uploads/` | ⚠️ 无异地备份，删机即丢 |
| 并发 | 单机单用户场景 | 不做压测，不做限流 |

---

## 7. 非功能需求

| 项 | 要求 |
| --- | --- |
| 首屏 | 本机环境 ≤2 秒可交互（地图瓦片除外）；RDS 唤醒期允许 3–8 秒并显示 loading |
| 单次标记提交 | 9 张照片 + 1 段录音，本机 ≤10 秒完成（逐张串行上传） |
| 图片 | 上传前长边 1280px、质量 0.7，目标 ≤200KB；服务端硬上限 1MB |
| 兼容性 | iOS Safari 16+、Android Chrome 110+、桌面 Chrome/Edge 最新版 |
| 权限 | 定位与麦克风均需用户显式授权，拒绝后功能降级但页面不崩 |
| 日志 | 所有业务写操作（新建 / 编辑 / 删除标记、建号、改号、重置密码、停用/启用）必须落 `audit_logs`（数据库不留痕，日志是唯一追溯手段）。⚠️ 登录**只签发 token、不写审计**，避免审计表被登录噪声淹没 |
| 数据链 | 全链路 GCJ-02，展示层不做坐标转换 |
| 安全 | 密码 bcrypt 哈希；token 存 localStorage（⚠️ XSS 可窃取，接受） |
| 接口时延 | 本机 ↔ 杭州 RDS 公网往返，P95 目标 ≤300ms（不含首次唤醒） |
| 部署件 | **零**：不产 Dockerfile / compose / nginx.conf / systemd unit / Caddyfile / `deploy/` |

---

## 8. 验收标准

1. 管理员建号后，该用户可用手机号 + 初始密码登录，且普通用户界面无任何管理入口；停用账号登录返回 403 与"已停用"提示
2. 地图拖动/缩放后仅加载视野内标记；`zoom<12` 时接口返回 413，界面出现"请放大地图查看"
3. 提交一条含 9 张照片的警告：图片经 `POST /api/uploads` 落 `backend/uploads/`，返回的 `url` 是相对路径，经 Vite 代理在页面上可正常显示
4. 上传超限（>1MB 图 / >5MB 录音）返回 413 并给出可读提示；`MediaRecorder` 不可用时录音降级但标记仍可提交
5. 管道线与关键点在地图上的位置与台账坐标实际位置偏差 <20 米（GCJ-02 全链路，无二次偏移）
6. 普通用户删除他人标记返回 403；管理员删除任意标记成功，`audit_logs` 增一条，且磁盘文件同步删除
7. 管理员尝试停用/降级自己时被拒绝（409）并给出提示
8. 关掉所有进程后，按 `README.dev.md` 冷启（后端 8210 + 前端 5173）：`/api/health` 返回 `{status:"ok",db:"ok"}`，浏览器控制台无 CORS 报错，手机同 WiFi 可登录、可看图、可录音回放

---

## 9. 风险与前置任务

### 9.1 实施前置任务

| # | 事项 | 阻塞什么 |
| --- | --- | --- |
| 1 | 申请高德开放平台账号，创建 **Web 端（JS API）Key** 与 **安全密钥 jscode**（本机调试通常不需域名白名单） | 地图完全不可用（否则报 `INVALID_USER_SCODE`） |
| 2 | 准备阿里云 RDS 实例与账号 `bing_postgresql`，确认库 `db_postgresql` 存在、白名单 `0.0.0.0/0`、外网地址可连 | 全部数据接口不可用 |
| 3 | 把 RDS 密码写进 `backend/.env`（**不贴对话、不进仓库**，特殊字符先 URL 编码） | 后端启动失败 |
| 4 | 准备管道几何顶点串与关键点台账（Excel / GeoJSON） | 地图上无管线与关键点 |
| 5 | **确认台账坐标系是 WGS-84 还是 GCJ-02**，若为 WGS-84 在 seed 前一次性转为 GCJ-02 | 错则全线偏移，返工极痛 |
| 6 | 本地端口 8210 / 5173 可用（8210 不在 WinNAT 保留段内） | 后端起不来 |

> 已取消的前置任务：开通腾讯云 COS、创建 Vercel 项目、开启 PostGIS 扩展、取 Neon pooler 串（M6 / D14 / D17）。

### 9.2 风险

| 级别 | 风险 | 说明 |
| --- | --- | --- |
| 中 | **RDS Serverless 冷启动延迟**（M9） | 实例 RCU 0.5–4 且**保留自动暂停**：久无请求后首次查询 3–8 秒。已用 `pool_pre_ping` + 启动预热吸收，前端必须有 loading 态；⚠️ 不要去控制台关自动暂停，也不用定时 ping 保活 |
| 中 | **本机与杭州 RDS 的公网时延**（M9） | 每次查询 +10–30ms，页面可感知但不影响单用户操作；不是实时大屏 |
| 低 | **本机 IP 变化不影响**（M9） | 白名单 `0.0.0.0/0`，换网络/换 WiFi 都不用改配置（代价是库对公网开放，⚠️ 仅限演示库） |
| 中 | 媒体只在本地磁盘 | `backend/uploads/` 无备份、无 CDN；换机/误删即丢，且不进 git |
| 中 | 高德个人 Key 配额 | 个人开发者账号有日调用量上限，商用需企业认证 |
| 中 | 单机运行 | 他人无法访问（用户已确认接受），不做内网穿透、不上云；⚠️ 演示只能当面或用同一 WiFi |
| 低 | 无 HTTPS | 本机 `localhost` / 局域网 IP 下 Geolocation 与 MediaRecorder 可用；⚠️ 跨网段或公网 IP 下浏览器会拒绝授权 |
| 低 | 信息堆积 | 警告无处置流程，仅靠人工删除清理，长期可能积累大量过时标记 |

---

## 10. 待定事项

| # | 事项 | 默认处理 |
| --- | --- | --- |
| 1 | 管道几何 / 台账数据格式（Excel 顶点串 / GeoJSON / SHP） | **不做导入接口**，直接整理进 `scripts/seed.py`；正式台账到位后另开一轮 |
| 2 | 台账坐标系 | 已定：**全链路 GCJ-02**（D15）；若原始为 WGS-84，seed 前一次性转换 |
| 3 | 离线 / 弱网策略 | 已定：**本轮不做**草稿队列，失败即报错并保留表单 |
| 4 | 关键点与管段的关联是否必填 | 默认 `pipeline_id` 可空 |
| 5 | 是否恢复"可部署形态"（HTTPS、域名、多端访问） | 本机演示足够；对外交付前需重新决策，并需替换为国内可备案方案 |

---

## 附录：决策记录（Decision Log）

| 编号 | 决策 | 结论 |
| --- | --- | --- |
| D1 | 警告与普通信息的关系 | 单表 + `kind` 字段区分，**无处置状态机**；警告靠人工删除清理 |
| D2 | 删除策略 | **硬删除**；创建者删自己的，管理员删全部；靠 `audit_logs` 追溯 |
| D3 | 附件规格 | 独立 `attachment` 表；最多 9 图 + 1 录音（≤60s）；两类标记同等支持 |
| D4 | 警告严重程度 | **不分级**，统一视觉，无筛选器 |
| D5 | 管理员在地图上的权限 | **无写入权限**，纯后台角色，不使用地图界面 |
| D6 | 登录方式 | 手机号 + 密码，管理员指定初始密码；不强制改密、无失败锁定 |
| D7 | 数据可见范围 | 所有普通用户一致；按地图视野 bbox 拉取，无片区隔离 |
| D8 | 关键点来源 | **系统预存资产台账**，非现场临时创建 |
| D9 | 关键点量级 | 原设 500–5000 条并聚合展示；**v1.3 实际种子 20 条**，聚合逻辑由前端保留，后端不实现 |
| D10 | 管道线 | ~~使用 PostGIS LineString 存储~~。**v1.3 作废**：改 `pipelines.path` jsonb 顶点串 `[[lng,lat],...]`，见 D14 / M1 |
| D11 | 媒体存储 | ~~腾讯云 COS 直传，后端只发临时凭证；弱网 IndexedDB 草稿~~。**v1.3 作废**：改 multipart 直传后端 + 本地磁盘，见 D16；草稿队列本轮不做 |
| D12 | ~~部署平台（EdgeOne）~~ **已作废** | ~~前后端部署在腾讯云 EdgeOne Pages 免费版~~。v1.1 方案，v1.2 回退为 Vercel，v1.3 彻底取消部署 |
| D13 | ~~部署平台（Vercel）~~ **已作废** | ~~前端静态 + 后端 Python Functions 同项目、Neon 数据库~~。v1.2 方案，v1.3 由 D17 取代（本机运行 + 阿里云 RDS） |
| **D14** | 数据库与空间能力 | 数据库为**阿里云 RDS PostgreSQL 18（Serverless）**，**不使用 PostGIS、不开启任何扩展**；bbox 用 `lat/lng` 双列 + 复合 btree |
| **D15** | 坐标系 | **全链路统一 GCJ-02**，取消"WGS-84 入库、展示转 GCJ-02"的约定；原始 WGS-84 台账在 seed 前一次性转换 |
| **D16** | 媒体上传 | 改为**单接口 multipart 直传后端**（`POST /api/uploads`），后端落本地磁盘并返回相对 URL；取消上传凭证 / 预签名 / STS 语义 |
| **D17** | 部署形态 | **取消部署**：前后端均在本机运行（5173 / 8210），只有数据库在云上；**不产 Dockerfile / compose / nginx.conf / systemd / Caddyfile**，不申请证书、不改 DNS、不碰备案 |
| **D18** | 认证 | 简化为 `POST /api/auth/login` + `GET /api/auth/me` 两个端点；JWT HS256（payload 仅 `sub/role/exp`，7 天）+ bcrypt 直调；不做 logout / 改密 |
| **D19** | 前端数据路径 | 只保留 **http 单数据路径**，删除运行时 mock 回退（不保留 `VITE_API_MODE` 之类开关）；`db.ts` 与 mock 种子全部删除 |
| **D20** | 跨域 | 因统一走 Vite 代理，前后端在浏览器视角**同源**，**不启用 CORSMiddleware**；上传返回的 `url` 必须是相对路径 |
