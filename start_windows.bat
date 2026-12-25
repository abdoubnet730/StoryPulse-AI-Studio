@echo off
setlocal
cd /d "%~dp0"
title StoryPulse AI Studio
echo.
echo  StoryPulse AI Studio - first-run setup
echo  This installs the free-first local app dependencies.
echo.
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher not found. Install Python 3.10 or newer from python.org and try again.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating the local Python environment...
  py -3 -m venv .venv
  if errorlevel 1 goto failed
)
call ".venv\Scripts\activate.bat"
echo Installing / updating requirements...
python -m pip install --upgrade pip
if errorlevel 1 goto failed
python -m pip install -r requirements.txt
if errorlevel 1 goto failed
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from the example. Add your local AI gateway key there if you want AI script generation.
)
if not exist "exports" mkdir exports
echo.
echo Starting StoryPulse at http://127.0.0.1:8000
echo Keep this window open while using the studio.
timeout /t 3 /nobreak >nul
start "" http://127.0.0.1:8000
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
goto end
:failed
echo.
echo Setup failed. Read the error above, check your internet connection, and try again.
pause
exit /b 1
:end
endlocal
