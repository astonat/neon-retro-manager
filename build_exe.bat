@echo off
title Building Argon_RetroManager.exe (Frameless OLED Edition)
echo [1/3] Installing required packages...
pip install -r requirements.txt

echo [2/3] Generating icon and compiling Argon_RetroManager.exe...
python -c "import importlib.util; s = importlib.util.spec_from_file_location('arm', 'Argon_RetroManager.pyw'); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); m.ensure_argon_icon()"
pyinstaller --noconfirm Argon_RetroManager.spec

echo [3/3] Copying live-editable web/ and argon_retro.ico next to EXE...
xcopy /E /I /Y "web" "dist\Argon_RetroManager\web"
copy /Y "argon_retro.ico" "dist\Argon_RetroManager\argon_retro.ico"
if exist "argon_retro_config.json" copy /Y "argon_retro_config.json" "dist\Argon_RetroManager\argon_retro_config.json"
if exist "argon_sources.json" copy /Y "argon_sources.json" "dist\Argon_RetroManager\argon_sources.json"

echo.
echo ============================================================================
echo BUILD COMPLETE: dist\Argon_RetroManager\Argon_RetroManager.exe
echo ============================================================================
pause
