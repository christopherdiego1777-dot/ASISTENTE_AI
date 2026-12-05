@echo off
REM ============================================================
REM  ASISTENTE_AI - Launcher robusto para Windows
REM  Funciona con doble clic, sin necesidad de admin
REM ============================================================

title ASISTENTE_AI - Iniciando...
color 0A

echo.
echo  ╔══════════════════════════════════════════════════════════╗
echo  ║                    ASISTENTE_AI                             ║
echo  ║              Asistente de escritorio modular                ║
echo  ╚══════════════════════════════════════════════════════════╝
echo.

REM -----------------------------------------------------------------
REM 1. Obtener directorio del script (funciona con espacios en ruta)
REM -----------------------------------------------------------------
set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%" 2>nul
if errorlevel 1 (
    echo ERROR: No se puede acceder a la carpeta del script
    echo Ruta: %SCRIPT_DIR%
    echo.
    pause
    exit /b 1
)
echo [OK] Directorio de trabajo: %SCRIPT_DIR%
echo.

REM -----------------------------------------------------------------
REM 2. Verificar Python (busca en PATH y ubicaciones comunes)
REM -----------------------------------------------------------------
echo [1/5] Buscando Python...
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
    echo ERROR: Python no encontrado en el sistema.
    echo.
    echo Soluciones:
    echo   1. Instala Python 3.10+ desde: https://www.python.org/downloads/
    echo   2. IMPORTANTE: Marca "Add Python to PATH" en el instalador
    echo   3. Reinicia el PC despues de instalar
    echo.
    pause
    exit /b 1
)

%PY_CMD% --version
echo [OK] Python detectado: %PY_CMD%
echo.

REM -----------------------------------------------------------------
REM 3. Crear/verificar entorno virtual
REM -----------------------------------------------------------------
echo [2/5] Preparando entorno virtual (.venv)...
if not exist ".venv" (
    echo    Creando entorno virtual...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo.
        echo ERROR: No se pudo crear el entorno virtual.
        echo Posibles causas: permisos, antivirus, ruta muy larga.
        echo.
        pause
        exit /b 1
    )
    echo    Entorno virtual creado.
) else (
    echo    Entorno virtual ya existe.
)
echo.

REM -----------------------------------------------------------------
REM 4. Activar venv e instalar dependencias
REM -----------------------------------------------------------------
echo [3/5] Instalando dependencias...
call .venv\Scripts\activate.bat
if errorlevel 1 (
    echo.
    echo ERROR: No se pudo activar el entorno virtual.
    echo Verifica que .venv\Scripts\activate.bat existe.
    echo.
    pause
    exit /b 1
)

echo    Actualizando pip...
python -m pip install --upgrade pip --quiet
if errorlevel 1 echo    [Advertencia] No se pudo actualizar pip, continuando...

echo    Instalando paquete ASISTENTE_AI...
pip install -e . --quiet
if errorlevel 1 (
    echo.
    echo [Advertencia] Error en 'pip install -e .', intentando instalacion basica...
    pip install pydantic pydantic-settings python-dotenv requests httpx psutil SpeechRecognition pyttsx3 PyAutoGUI chromadb sentence-transformers fastapi uvicorn python-multipart --quiet
    if errorlevel 1 (
        echo ERROR: Fallo instalando dependencias basicas.
        echo Ejecuta manualmente: pip install -e .
        echo.
        pause
        exit /b 1
    )
)
echo [OK] Dependencias instaladas.
echo.

REM -----------------------------------------------------------------
REM 5. Verificar/crear archivo .env
REM -----------------------------------------------------------------
echo [4/5] Verificando configuracion (.env)...
if not exist ".env" (
    if exist ".env.example" (
        copy /y .env.example .env >nul
        echo    .env creado desde .env.example
    ) else (
        echo    Creando .env basico...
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
        echo    .env basico creado
    )
) else (
    echo    .env ya existe.
)
echo.

REM -----------------------------------------------------------------
REM 6. Verificar main.py
REM -----------------------------------------------------------------
echo [5/5] Verificando punto de entrada...
if not exist "main.py" (
    echo.
    echo ERROR: No se encuentra main.py en la carpeta del proyecto.
    echo Asegurate de extraer el ZIP completo o clonar el repo con git.
    echo.
    pause
    exit /b 1
)
echo [OK] main.py encontrado.
echo.

REM -----------------------------------------------------------------
REM 7. LANZAR GUI
REM -----------------------------------------------------------------
echo.
echo  ╔══════════════════════════════════════════════════════════╗
echo  ║  Iniciando interfaz grafica (GUI)...                       ║
echo  ╚══════════════════════════════════════════════════════════╝
echo.

REM Ejecutar GUI - mostrar errores en consola para depuracion
python main.py --mode gui
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% neq 0 (
    echo.
    echo ============================================================
    echo  La GUI termino con codigo de error: %EXIT_CODE%
    echo ============================================================
    echo.
    echo Posibles causas:
    echo   - Falta LLM_API_KEY en .env (edita el archivo .env)
    echo   - Error de dependencias (ejecuta: pip install -e .)
    echo   - Problema con Tkinter (reinstala Python con 'tcl/tk')
    echo.
    echo Intentando modo CLI como alternativa...
    echo.
    python main.py --mode cli
    set "EXIT_CODE=%ERRORLEVEL%"
)

echo.
echo ============================================================
echo  ASISTENTE_AI finalizado (codigo: %EXIT_CODE%)
echo ============================================================
echo.
echo Presiona ENTER para cerrar...
pause >nul