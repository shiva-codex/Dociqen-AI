@echo off
setlocal
cd /d "%~dp0"

if not exist .venv (
  echo Creating virtual environment...
  py -3.11 -m venv .venv 2>nul || python -m venv .venv
)
call .venv\Scripts\activate.bat

echo Installing dependencies...
python -m pip install --disable-pip-version-check -q -r requirements.txt

if not exist .env (
  copy .env.example .env >nul
  echo Created .env from .env.example. Add your GROQ_API_KEY there for full answers.
)

echo.
echo Dociqen AI is starting on http://localhost:8000  (Ctrl+C to stop)
python main.py
