@echo off
setlocal
set "LOCALAPPDATA="
set "imagePython=%~dp0..\..\.venv\Scripts\python.exe"
if not exist "%imagePython%" (
  echo The project environment is missing. Run uv sync --locked in the project folder.
  pause
  exit /b 1
)
"%imagePython%" -I -B -m openai_image_mcp.owner_settings --client amazon_quick --action window
if errorlevel 1 (
  echo Could not open image settings.
  pause
  exit /b 1
)
