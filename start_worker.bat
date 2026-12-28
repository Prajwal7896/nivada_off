@echo off
cd /d D:\project\nivadaAI
call venv\Scripts\activate.bat
python -m backend.worker
