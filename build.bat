@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Сборка Sklad.exe ...

if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -r requirements.txt pyinstaller

pyinstaller --noconfirm --clean --onedir --name Sklad ^
  --icon NONE ^
  --add-data "app\static;app\static" ^
  --collect-all zxingcpp ^
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on ^
  main.py

copy /y .env.example dist\Sklad\.env.example >nul
if exist .env copy /y .env dist\Sklad\.env >nul
if exist cloudflared.exe copy /y cloudflared.exe dist\Sklad\ >nul

echo.
echo Готово: папка dist\Sklad. Запуск — Sklad.exe
echo Эту папку можно скопировать на любой компьютер с Windows (Python не нужен).
pause
