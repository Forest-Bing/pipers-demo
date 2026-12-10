@echo off
rem Backend only. Port 8210: 8000 falls in the Windows WinNAT reserved range (7998-8097).
cd /d "%~dp0"
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8210
