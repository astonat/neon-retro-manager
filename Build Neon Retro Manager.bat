@echo off
title Building Neon Retro Manager (Portable Windows)
cd /d "%~dp0"

echo [1/3] Building Python RomGoGetter + Library Engine sidecar...
pyinstaller --noconfirm --distpath dist engine\neon-engine.spec
if errorlevel 1 goto :err

echo [2/3] Ensuring npm dependencies...
if not exist "node_modules\electron\dist\electron.exe" (
    call npm install
)

echo [3/3] Building portable Neon Retro Manager.exe with electron-builder...
call npm run dist
if errorlevel 1 goto :err

echo.
echo ============================================================================
echo BUILD COMPLETE! Check C:\RetroManager\dist\
echo ============================================================================
pause
exit /b 0

:err
echo Build failed with exit code %errorlevel%.
pause
exit /b %errorlevel%
