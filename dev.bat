@echo off
rem One-click dev startup: backend 8210 + frontend 5173.
rem Each service opens its own window; closing the window stops that service.
rem Keep comments ASCII: a GBK console misreads UTF-8 rem lines and breaks parsing.
start "pipe-api" cmd /k "cd /d %~dp0backend && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8210"
start "pipe-web" cmd /k "cd /d %~dp0frontend && npm run dev"
