@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First-time setup: uv sync --locked --extra cuda
  echo See README.md for the CPU option and local models.
  pause
  popd
  exit /b 2
)
".venv\Scripts\python.exe" -B -X utf8 -m motioncapture studio %*
set "status=%errorlevel%"
if not "%status%"=="0" pause
popd
exit /b %status%
