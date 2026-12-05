@echo off
REM =====================================================================
REM ASISTENTE_AI - Instalador Plug-and-Play (Batch version)
REM =====================================================================

setlocal enabledelayedexpansion

echo +==============================================================+
echo ^|          ASISTENTE_AI - Instalador Plug-and-Play              ^|
echo ^|                  v0.2.0 - Jarvis Next-Gen                      ^|
echo +==============================================================+
echo.

REM ---------------------------------------------------------------------
REM 1. DETECT PYTHON
REM ---------------------------------------------------------------------
echo [1/7] Detectando Python...
set PYTHON_CMD=
for %%C in (python python3 py) do (
    if not defined PYTHON_CMD (
        %%C --version >nul 2>&1 && set PYTHON_CMD=%%C
    )
)
if not defined PYTHON_CMD (
    echo [ERROR] Python 3.10+ no encontrado. Instala desde https://python.org
    pause
    exit /b 1
)
echo [OK] Python encontrado: !PYTHON_CMD!

REM ---------------------------------------------------------------------
REM 2. DETECT NODE (optional)
REM ---------------------------------------------------------------------
echo [2/7] Detectando Node.js...
set NODE_AVAILABLE=0
node --version >nul 2>&1 && set NODE_AVAILABLE=1
if !NODE_AVAILABLE!==1 (
    echo [OK] Node.js encontrado
) else (
    echo [WARN] Node.js no encontrado. Frontend no se compilara.
)

REM ---------------------------------------------------------------------
REM 3. CREATE VENV
REM ---------------------------------------------------------------------
echo [3/7] Creando entorno virtual...
if exist ".venv" (
    echo [INFO] Entorno virtual ya existe
) else (
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Fallo creando venv
        pause
        exit /b 1
    )
    echo [OK] Entorno virtual creado
)

REM ---------------------------------------------------------------------
REM 4. INSTALL PYTHON DEPS
REM ---------------------------------------------------------------------
echo [4/7] Instalando dependencias Python...
.venv\Scripts\pip.exe install --upgrade pip -q
.venv\Scripts\pip.exe install -r requirements.txt -q
if errorlevel 1 (
    echo [ERROR] Fallo instalando dependencias
    pause
    exit /b 1
)
echo [OK] Dependencias instaladas

REM ---------------------------------------------------------------------
REM 5. GENERATE .env
REM ---------------------------------------------------------------------
echo [5/7] Configurando variables de entorno...
if exist ".env" (
    echo [INFO] .env ya existe
) else if exist ".env.example" (
    copy .env.example .env >nul
    echo [OK] .env creado desde .env.example
    echo [WARN] EDITA .env y agrega tu LLM_API_KEY de NVIDIA NIM
) else (
    echo [WARN] .env.example no encontrado
)

REM ---------------------------------------------------------------------
REM 5b. CREATE PORCUPINE KEYWORDS DIR
REM ---------------------------------------------------------------------
echo [5b] Configurando wake word...
if not exist "core\voice\keywords" mkdir core\voice\keywords
if not exist "core\voice\keywords\hey_jarvis.ppn" (
    echo [INFO] Creando placeholder hey_jarvis.ppn
    echo [PLACEHOLDER - Download real .ppn from Picovoice Console] > core\voice\keywords\hey_jarvis.ppn
    echo [WARN] DESCARGA hey_jarvis.ppn real desde https://console.picovoice.ai
)

REM ---------------------------------------------------------------------
REM 6. BUILD FRONTEND (optional)
REM ---------------------------------------------------------------------
if %NODE_AVAILABLE%==1 (
    echo [6/7] Compilando frontend React...
    cd ui\web\frontend
    if not exist "node_modules" (
        echo [INFO] Instalando dependencias npm...
        npm install >nul 2>&1
    )
    echo [INFO] Ejecutando build...
    npm run build >nul 2>&1
    if errorlevel 1 (
        echo [WARN] Build frontend fallo ^(revisa con 'npm run build'^)
    ) else (
        echo [OK] Frontend compilado en ui/web/frontend/dist
    )
    cd ..\..\..
) else (
    echo [6/7] Saltando frontend (Node.js no disponible)
)

REM ---------------------------------------------------------------------
REM 7. VERIFICATION
REM ---------------------------------------------------------------------
echo [7/7] Verificando instalacion...
.venv\Scripts\python.exe -c "import core; import plugins; print('OK')" >nul 2>&1
if errorlevel 1 (
    echo [WARN] Test de importacion con avisos
) else (
    echo [OK] Importacion de modulos OK
)

REM ---------------------------------------------------------------------
REM SUCCESS
REM ---------------------------------------------------------------------
echo.
echo +==============================================================+
echo ^|                    INSTALACION COMPLETA                       ^|
echo +==============================================================+
echo.
echo PROXIMOS PASOS:
echo   1. Edita .env y agrega tu LLM_API_KEY de NVIDIA NIM
echo   2. (Opcional) Descarga hey_jarvis.ppn de Picovoice Console
echo   3. Ejecuta: .venv\Scripts\python.exe main.py --mode gui
echo.
echo COMANDOS UTILES:
echo   CLI:        .venv\Scripts\python.exe main.py
echo   Voice:      .venv\Scripts\python.exe main.py --mode voice
echo   Web API:    .venv\Scripts\python.exe -m uvicorn ui.web.main:app --reload
echo   Frontend:   cd ui/web/frontend ^&^& npm run dev
echo.
pause