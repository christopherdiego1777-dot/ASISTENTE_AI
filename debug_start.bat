@echo off
REM ============================================================
REM  ASISTENTE_AI - Debug launcher (ejecutar desde cmd.exe)
REM  Muestra TODOS los errores paso a paso
REM ============================================================

title ASISTENTE_AI - DEBUG MODE
color 0E
chcp 65001 >nul

echo.
echo ============================================================
echo  ASISTENTE_AI - MODO DEBUG
echo ============================================================
echo.

set "SCRIPT_DIR=%~dp0"
echo [DEBUG] Script dir: %SCRIPT_DIR%
cd /d "%SCRIPT_DIR%"
echo [DEBUG] Working dir: %CD%
echo.

REM 1. Python
echo [1] Probando Python...
python --version
if errorlevel 1 (
    echo [FAIL] python no en PATH
    py --version
    if errorlevel 1 (
        echo [FAIL] py tampoco
        echo.
        echo INSTALA PYTHON: https://www.python.org/downloads/
        echo Marca "Add Python to PATH"
        pause
        exit /b 1
    ) else (
        set PY_CMD=py
        echo [OK] Usando py
    )
) else (
    set PY_CMD=python
    echo [OK] Usando python
)
%PY_CMD% --version
echo.

REM 2. Venv
echo [2] Verificando .venv...
if not exist ".venv" (
    echo [INFO] Creando .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [FAIL] No se pudo crear .venv
        pause
        exit /b 1
    )
) else (
    echo [OK] .venv existe
)

echo [3] Activando .venv...
if not exist ".venv\Scripts\activate.bat" (
    echo [FAIL] Falta .venv\Scripts\activate.bat
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
echo [OK] Venv activado

REM 4. Deps
echo [4] Instalando dependencias...
%PY_CMD% -m pip install --upgrade pip
%PY_CMD% -m pip install -e .
if errorlevel 1 (
    echo [WARN] Reintentando con paquetes basicos...
    %PY_CMD% -m pip install pydantic pydantic-settings python-dotenv requests httpx psutil SpeechRecognition pyttsx3 PyAutoGUI chromadb sentence-transformers fastapi uvicorn python-multipart
)

REM 5. .env
echo [5] Verificando .env...
if not exist ".env" (
    if exist ".env.example" (
        copy /y .env.example .env
    ) else (
        echo LLM_API_KEY= > .env
        echo LLM_BASE_URL=https://integrate.api.nvidia.com/v1 >> .env
        echo LLM_MODEL=nvidia/nemotron-3-ultra-550b-a55b >> .env
        echo ASSISTANT_NAME=Jarvis >> .env
        echo VOICE_ENABLED=true >> .env
    )
    echo [OK] .env creado
) else (
    echo [OK] .env existe
)

REM 6. GUI
echo.
echo [6] LANZANDO GUI...
echo ============================================================
%PY_CMD% main.py --mode gui
set ERR=%ERRORLEVEL%

if not "%ERR%"=="0" (
    echo.
    echo [ERROR] GUI fallo con codigo %ERR%
    echo Causas: falta LLM_API_KEY en .env
    echo Key gratis: https://build.nvidia.com/explore
    echo.
    echo Intentando CLI...
    %PY_CMD% main.py --mode cli
)

echo.
echo ============================================================
echo FIN (codigo %ERR%)
echo ============================================================
pause