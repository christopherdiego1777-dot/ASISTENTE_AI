@echo off
chcp 65001 >nul
title ASISTENTE_AI - Iniciando...

echo.
echo  ╔══════════════════════════════════════════════════════════╗
echo  ║                    ASISTENTE_AI                             ║
echo  ║              Asistente de escritorio modular                ║
echo  ╚══════════════════════════════════════════════════════════╝
echo.

REM Obtener la ruta del script
set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

REM Verificar Python
echo [1/4] Verificando Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo.
    echo ERROR: Python no esta instalado o no esta en el PATH.
    echo.
    echo Por favor instala Python 3.10+ desde:
    echo   https://www.python.org/downloads/
    echo.
    echo IMPORTANTE: Marca "Add Python to PATH" durante la instalacion.
    echo.
    pause
    exit /b 1
)
echo    OK - Python detectado

REM Verificar/crear entorno virtual
echo [2/4] Preparando entorno virtual...
if not exist ".venv" (
    echo    Creando entorno virtual...
    python -m venv .venv
    if errorlevel 1 (
        echo    ERROR: No se pudo crear el entorno virtual
        pause
        exit /b 1
    )
)

REM Activar entorno virtual e instalar dependencias
echo [3/4] Instalando/actualizando dependencias...
call .venv\Scripts\activate.bat >nul
python -m pip install --upgrade pip >nul 2>&1
pip install -e . >nul 2>&1
if errorlevel 1 (
    echo.
    echo ADVERTENCIA: Hubo problemas instalando dependencias.
    echo Intentando instalar solo las principales...
    pip install pydantic pydantic-settings python-dotenv requests httpx psutil SpeechRecognition pyttsx3 PyAutoGUI chromadb sentence-transformers fastapi uvicorn python-multipart >nul 2>&1
)

REM Verificar archivo .env
echo [4/4] Verificando configuracion...
if not exist ".env" (
    if exist ".env.example" (
        copy .env.example .env >nul
        echo    Archivo .env creado desde .env.example
    ) else (
        echo    Creando .env basico...
        echo LLM_API_KEY= > .env
        echo LLM_BASE_URL=https://integrate.api.nvidia.com/v1 > .env
        echo LLM_MODEL=meta/llama-3.1-70b-instruct > .env
        echo ASSISTANT_NAME=Jarvis > .env
        echo VOICE_ENABLED=true > .env
        echo LOG_LEVEL=INFO > .env
    )
)

echo.
echo  ╔══════════════════════════════════════════════════════════╗
echo  ║  Iniciando interfaz grafica (GUI)...                       ║
echo  ╚══════════════════════════════════════════════════════════╝
echo.

REM Iniciar GUI
python main.py --mode gui

REM Si hay error, mostrar mensaje
if errorlevel 1 (
    echo.
    echo Hubo un error al iniciar la interfaz grafica.
    echo Intentando modo CLI como alternativa...
    echo.
    python main.py --mode cli
)

echo.
echo ASISTENTE_AI finalizado.
pause