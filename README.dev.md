# 本地运行

前后端都在本机跑，只有数据库在云上（阿里云 RDS）。不部署、不做 HTTPS、不配 CORS。

## 1. 起后端

双击 `dev.bat`，或：

```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8210
```

- 端口是 **8210**，不是 8000（Windows WinNAT 保留了 7998–8097，8000 绑不上，报 `WinError 10013`）
- 探活：<http://127.0.0.1:8210/api/health> 应返回 `{"status":"ok","db":"ok"}`
- 接口文档：<http://127.0.0.1:8210/docs>

## 2. 起前端

```bash
cd frontend
npm run dev
```

打开 <http://localhost:5173>。前端所有 `/api/*` 请求由 Vite 代理转发到 8210，浏览器视角是**同源**，所以没有跨域问题。

演示账号：

| 角色 | 手机号 | 密码 |
| --- | --- | --- |
| 管理员 | 13900001001 | admin123 |
| 巡线员 | 13800006027 | 123456 |

## 3. 数据库

`.env` 里的 `DATABASE_URL` 已指向 RDS（库 `db_postgresql`，账号 `bing_postgresql`）。

```bash
# 首次或想重置演示数据（会清空业务表，不动 demo_user）
cd backend && uv run python scripts/seed.py --force
```

RDS 是 Serverless，久无请求会自动暂停，下次连接有 3–8 秒唤醒。后端 `lifespan` 在启动时预热一次，把这段等待挡在启动阶段。

## 4. 手机上看

手机与本机同 WiFi，然后：

```bash
cd frontend && npm run dev -- --host
```

手机打开 `http://<本机局域网IP>:5173`。图片走相对路径 `/api/uploads/...`，由同一个代理转发，所以能正常显示（前提：`VITE_API_BASE` 留空，别填绝对地址）。

## 5. 常见问题

| 现象 | 原因 |
| --- | --- |
| 后端起不来，`WinError 10013` | 又用了 8000；改回 8210 |
| 前端所有接口 404 | 后端路由前缀没挂 `/api`，或代理目标端口不对 |
| 图片裂图 | `VITE_API_BASE` 被填成了 `http://127.0.0.1:8210`，清空即可 |
| 首次打开等几秒 | RDS Serverless 唤醒，属正常 |
