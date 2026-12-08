@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==============================================
echo   Compilando Wasap Masivo (.exe)
echo ==============================================

if not exist .venv (
    echo Creando entorno virtual...
    python -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
python -m pip install -r requirements.txt -q || goto :error

python make_icon.py || goto :error

if not exist vendor mkdir vendor
echo Descargando la ultima version del motor WA-JS...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; try { Invoke-WebRequest 'https://github.com/wppconnect-team/wa-js/releases/latest/download/wppconnect-wa.js' -OutFile 'vendor\wppconnect-wa.js' -UseBasicParsing } catch { Write-Host 'Aviso: no se pudo descargar, se usa la copia existente.' }"

pyinstaller --noconfirm --clean --onefile --windowed ^
  --name "WasapMasivo" ^
  --icon icon.ico ^
  --add-data "icon.ico;." ^
  --add-data "icon.png;." ^
  --add-data "vendor\wppconnect-wa.js;vendor" ^
  --collect-data customtkinter ^
  --collect-all selenium ^
  app.py || goto :error

echo.
echo LISTO: dist\WasapMasivo.exe
goto :eof

:error
echo.
echo *** Hubo un error durante la compilacion ***
pause
exit /b 1
