@echo off
setlocal
cd /d "%~dp0"
poetry run pyinstaller --noconfirm --clean MediaManagement.spec
if %ERRORLEVEL% NEQ 0 (
    echo Build falhou com codigo %ERRORLEVEL%.
    exit /b %ERRORLEVEL%
)
echo Executavel gerado em dist\MediaManagement\MediaManagement.exe
