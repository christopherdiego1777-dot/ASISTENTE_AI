@echo off
REM ============================================================
REM  ASISTENTE_AI - Launcher para Windows (VERBOSE + NO CIERRE)
REM  Doble clic = GUI estilo Jarvis
REM ============================================================

title ASISTENTE_AI - Iniciando...
color 0A
chcp 65001 >nul

REM --- Config -------------------------------------------------
set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"
if errorlevel 1 (
    echo ERROR: No se puede cambiar al directorio %SCRIPT_DIR%
    pause
    exit /b 1
)

cls
echo.
echo  +----------------------------------------------------------+
echo  ^|  ASISTENTE_AI  v0.1                                      ^|
echo  ^|  Asistente de escritorio modular                         ^|
echo  +----------------------------------------------------------+
echo.

REM --- 1. Python ----------------------------------------------
echo [1/6] Buscando Python...
set "PY_CMD="
python --version >nul 2>&1
if not errorlevel 1 set "PY_CMD=python"
if not defined PY_CMD (
    py -3 --version >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    py --version >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py"
)

if not defined PY_CMD (
    echo.
    echo  +----------------------------------------------------------+
    echo  ^|  ERROR: Python NO encontrado                             ^|
    echo  ^|                                                          ^|
    echo  ^|  1. Instala Python 3.10+ desde:                          ^|
    echo  ^|     https://www.python.org/downloads/                    ^|
    echo  ^|  2. Marca "Add Python to PATH" en el instalador          ^|
    echo  ^|  3. Reinicia el PC                                       ^|
    echo  +----------------------------------------------------------+
    echo.
    pause
    exit /b 1
)

echo [OK] Python encontrado: %PY_CMD%
%PY_CMD% --version
echo.

REM --- 2. Entorno virtual -------------------------------------
echo [2/6] Preparando entorno virtual (.venv)...
if not exist ".venv" (
    echo      Creando .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo.
        echo  ERROR: No se pudo crear .venv
        echo  Causas: permisos, antivirus, ruta muy larga
        echo.
        pause
        exit /b 1
    )
    echo      .venv creado OK
) else (
    echo      .venv ya existe
)
echo [OK] Entorno virtual listo
echo.

REM --- 3. Activar venv ----------------------------------------
echo [3/6] Activando entorno virtual...
if not exist ".venv\Scripts\activate.bat" (
    echo.
    echo  ERROR: No se encuentra .venv\Scripts\activate.bat
    echo  El entorno virtual esta danado.
    echo.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
if errorlevel 1 (
    echo.
    echo  ERROR: No se pudo activar el entorno virtual
    echo.
    pause
    exit /b 1
)
echo [OK] Entorno virtual activado
echo.

REM --- 4. Dependencias ----------------------------------------
echo [4/6] Verificando dependencias...
python -c "import core, pydantic, fastapi, croniter, jinja2, yaml, aiohttp, urllib3, PIL" >nul 2>&1
if errorlevel 1 (
    echo      Instalando dependencias, la primera vez puede tardar...
    python -m pip install --upgrade pip --quiet
    pip install -e . --quiet
    if errorlevel 1 (
        echo      [WARN] Fallo 'pip install -e .', instalando paquetes basicos...
        pip install pydantic pydantic-settings python-dotenv requests httpx psutil SpeechRecognition pyttsx3 PyAutoGUI chromadb sentence-transformers fastapi uvicorn python-multipart --quiet
        if errorlevel 1 (
            echo.
            echo  ERROR: No se pudieron instalar las dependencias
            echo  Intenta manual: pip install -e .
            echo.
            pause
            exit /b 1
        )
    )
)
echo [OK] Dependencias listas
echo.

REM --- 5. Configuracion .env ----------------------------------
echo [5/6] Verificando configuracion (.env)...
if not exist ".env" (
    if exist ".env.example" (
        copy /y .env.example .env >nul
        echo      .env creado desde .env.example
        echo      [IMPORTANTE] Edita .env y agrega tu LLM_API_KEY
    ) else (
        echo      Creando .env basico...
        echo LLM_API_KEY= > .env
        echo LLM_BASE_URL=https://integrate.api.nvidia.com/v1 >> .env
        echo LLM_MODEL=nvidia/nemotron-3-ultra-550b-a55b >> .env
        echo LLM_TEMPERATURE=0.7 >> .env
        echo LLM_MAX_TOKENS=2048 >> .env
        echo LLM_TIMEOUT_SECONDS=30 >> .env
        echo ASSISTANT_NAME=Jarvis >> .env
        echo VOICE_ENABLED=true >> .env
        echo VOICE_LANGUAGE=es-ES >> .env
        echo VOICE_RATE=180 >> .env
        echo VOICE_LISTEN_TIMEOUT=5 >> .env
        echo VOICE_PHRASE_TIME_LIMIT=10 >> .env
        echo PORCUPINE_ACCESS_KEY= >> .env
        echo PORCUPINE_KEYWORD_PATHS= >> .env
        echo PORCUPINE_SENSITIVITY=0.5 >> .env
        echo PLUGINS_PATH=plugins >> .env
        echo LOG_PATH=logs >> .env
        echo DATA_PATH=data >> .env
        echo      .env basico creado
    )
) else (
    echo      .env ya existe
)
echo [OK] Configuracion lista
echo.

REM --- 6. Verificar main.py -----------------------------------
echo [6/6] Verificando main.py...
if not exist "main.py" (
    echo.
    echo  ERROR: No se encuentra main.py
    echo  Asegurate de extraer el ZIP completo ^(clic derecho ^> Extraer todo^)
    echo.
    pause
    exit /b 1
)
echo [OK] main.py encontrado
echo.

REM --- 7. LANZAR GUI (usando python del venv) -----------------
cls
echo.
echo  +----------------------------------------------------------+
echo  ^|  Iniciando ASISTENTE_AI...                               ^|
echo  +----------------------------------------------------------+
echo.

python main.py --mode gui
set "ERR=%ERRORLEVEL%"

if not "%ERR%"=="0" (
    echo.
    echo  +----------------------------------------------------------+
    echo  ^|  La GUI termino con error, codigo %ERR%                  ^|
    echo  ^|                                                          ^|
    echo  ^|  Causas comunes:                                         ^|
    echo  ^|   - Falta LLM_API_KEY en .env, edita el archivo          ^|
    echo  ^|   - Key gratis: https://build.nvidia.com/explore         ^|
    echo  ^|   - Primera vez: espera a que descargue modelos          ^|
    echo  ^|   - tkinter no disponible: usa Python de python.org      ^|
    echo  +----------------------------------------------------------+
    echo.
    echo  Intentando modo texto ^(CLI^)...
    echo.
    python main.py --mode cli
)

echo.
echo  +----------------------------------------------------------+
echo  ^|  ASISTENTE_AI finalizado                                 ^|
echo  +----------------------------------------------------------+
echo.
echo Presiona ENTER para cerrar...
pause >nul
