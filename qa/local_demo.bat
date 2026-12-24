@echo off
rem Shows the system from this computer when the hosted server is not available.
rem Close the two small windows to stop it.
title RouteMind local demo
cd /d "%~dp0.."
set PYTHONUTF8=1
if not exist "fleet-dashboard\.next-local\BUILD_ID" (
  echo Preparing the pages once. This takes a few minutes...
  pushd fleet-dashboard
  set NEXT_DIST_DIR=.next-local
  set NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
  set NEXT_TELEMETRY_DISABLED=1
  call npx next build
  popd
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
