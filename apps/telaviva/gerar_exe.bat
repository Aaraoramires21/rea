@echo off
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
)
.venv\Scripts\python -m pip install -r requirements.txt pyinstaller
.venv\Scripts\pyinstaller --noconfirm --windowed --name TelaViva --collect-all imageio_ffmpeg --collect-all soundcard --collect-all dxcam telaviva.py
echo.
echo Pronto. O programa esta em dist\TelaViva\TelaViva.exe
pause
