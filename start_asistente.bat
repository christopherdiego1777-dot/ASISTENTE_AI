@echo off
REM ============================================================
REM  ASISTENTE_AI - Launcher para Windows
REM  Doble clic = GUI estilo Jarvis
REM ============================================================

title ASISTENTE_AI
color 0A
chcp 65001 >nul

REM ─── Config ────────────────────────────────────────────────
set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%" 2>nul

cls
echo.
echo  +----------------------------------------------------------+
echo  |  ██████  ██████  ██████  ██      ███████ ██████          |
echo  | ██    ██ ██   ██ ██   ██ ██      ██      ██   ██         |
echo  | ██    ██ ██████  ██   ██ ██      █████   ██████          |
echo  | ██    ██ ██   ██ ██   ██ ██      ██      ██   ██         |
echo  |  ██████  ██   ██ ██████  ███████ ███████ ██   ██         |
echo  |                                                          |
echo  |       Asistente de escritorio modular  v0.1              |
echo  +----------------------------------------------------------+
echo.

REM ─── 1. Python ─────────────────────────────────────────────
echo [....] Buscando Python...
set "PY_CMD="
python --version >nul 2>&1 && set "PY_CMD=python"
if not defined PY_CMD py -3 --version >nul 2>&1 && set "PY_CMD=py -3"
if not defined PY_CMD py --version >nul 2>&1 && set "PY_CMD=py"

if not defined PY_CMD (
    echo.
    echo  +----------------------------------------------------------+
    echo  |  ERROR: Python NO encontrado                              |
    echo  |                                                          |
    echo  |  1. Instala Python 3.10+ desde:                          |
    echo  |     https://www.python.org/downloads/                    |
    echo  |  2. Marca "Add Python to PATH" en el instalador          |
    echo  |  3. Reinicia el PC                                       |
    echo  +----------------------------------------------------------+
    echo.
    pause
    exit /b 1
)

echo [OK] Python: %PY_CMD%
%PY_CMD% --version
echo.

REM ─── 2. Entorno virtual ────────────────────────────────────
echo [....] Preparando entorno virtual...
if not exist ".venv" (
    %PY_CMD% -m venv .venv >nul 2>&1
    if errorlevel 1 (
        echo  ERROR: No se pudo crear .venv (permisos/antivirus?)
        pause & exit /b 1
    )
)
echo [OK] Entorno virtual listo
echo.

REM ─── 3. Dependencias ───────────────────────────────────────
echo [....] Instalando dependencias...
call .venv\Scripts\activate.bat >nul
python -m pip install --upgrade pip --quiet >nul 2>&1
pip install -e . --quiet >nul 2>&1
if errorlevel 1 (
    pip install pydantic pydantic-settings python-dotenv requests httpx psutil SpeechRecognition pyttsx3 PyAutoGUI chromadb sentence-transformers fastapi uvicorn python-multipart --quiet >nul 2>&1
)
echo [OK] Dependencias instaladas
echo.

REM ─── 4. Configuración .env ─────────────────────────────────
if not exist ".env" (
    if exist ".env.example" (
        copy /y .env.example .env >nul
    ) else (
        (
            echo LLM_API_KEY=
            echo LLM_BASE_URL=https://integrate.api.nvidia.com/v1
            echo LLM_MODEL=meta/llama-3.1-70b-instruct
            echo LLM_TEMPERATURE=0.7
            echo LLM_MAX_TOKENS=2048
            echo LLM_TIMEOUT_SECONDS=30
            echo ASSISTANT_NAME=Jarvis
            echo VOICE_ENABLED=true
            echo VOICE_LANGUAGE=es-ES
            echo VOICE_RATE=180
            echo VOICE_LISTEN_TIMEOUT=5
            echo VOICE_PHRASE_TIME_LIMIT=10
            echo PORCUPINE_ACCESS_KEY=
            echo PORCUPINE_KEYWORD_PATHS=
            echo PORCUPINE_SENSITIVITY=0.5
            echo PLUGINS_PATH=plugins
            echo LOG_PATH=logs
            echo DATA_PATH=data
        ) > .env
    )
)

REM ─── 5. LANZAR GUI ─────────────────────────────────────────
cls
echo.
echo  +----------------------------------------------------------+
echo  |  Iniciando ASISTENTE_AI...                                |
echo  +----------------------------------------------------------+
echo.

python main.py --mode gui
set "ERR=%ERRORLEVEL%"

if %ERR% neq 0 (
    echo.
    echo  +----------------------------------------------------------+
    echo  |  La GUI terminó con error (codigo %ERR%)                |
    echo  |                                                          |
    echo  |  Causas comunes:                                       |
    echo  |   - Falta LLM_API_KEY en .env (edita el archivo)       |
    echo  |   - Key gratis: https://build.nvidia.com/explore       |
    echo  |   - Primera vez: espera a que descargue modelos        |
    echo  +----------------------------------------------------------+
    echo.
    echo  Intentando modo texto (CLI)...
    echo.
    python main.py --mode cli
)

echo.
echo  +----------------------------------------------------------+
echo  |  ASISTENTE_AI finalizado                                 |
echo  +----------------------------------------------------------+
echo.
pause >nul