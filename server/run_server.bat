@echo off
cd /d D:\shangke\zhou\server
set PYTHONPATH=
D:\shangke\zhou\server\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000