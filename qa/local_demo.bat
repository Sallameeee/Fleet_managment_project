@echo off
rem Shows the system from this computer when the hosted server is not available.
rem Close the two small windows to stop it.
title RouteMind local demo
cd /d "%~dp0.."
set PYTHONUTF8=1
rem The pages are prepared again whenever the dashboard's code changed since the last time.
fleet-management\venv\Scripts\python.exe qa\local_build.py
if errorlevel 3 (
  pause
) else if errorlevel 1 (
  pause
  exit /b 1
)
start "RouteMind server" /min cmd /c "fleet-management\venv\Scripts\python.exe qa\local_demo_server.py || pause"
set NEXT_DIST_DIR=.next-local
start "RouteMind pages" /min cmd /c "cd fleet-dashboard && npx next start -p 3000 || pause"
echo Starting...
:wait
ping -n 4 127.0.0.1 >nul
curl -s -o nul http://127.0.0.1:8000/ || goto wait
curl -s -o nul http://127.0.0.1:3000/ || goto wait
if not defined NOBROWSER start http://localhost:3000/org-login
