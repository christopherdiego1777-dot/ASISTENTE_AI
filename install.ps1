<# 
.SYNOPSIS
    Instalador plug-and-play para ASISTENTE_AI
.DESCRIPTION
    Detecta Python/Node, crea venv, instala dependencias, compila frontend,
    genera .env y crea shortcuts.
.NOTES
    Ejecutar como Administrator para shortcuts en Start Menu (opcional)
#>

param(
    [switch]$NoShortcuts,
    [switch]$NoFrontend,
    [switch]$DevMode,
    [string]$PythonPath = "python"
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$projectDir = $scriptDir

Write-Host "╔══════════════════════════════════════════════════════════════╗" -ForegroundColor Cyan
Write-Host "║          ASISTENTE_AI - Instalador Plug-and-Play              ║" -ForegroundColor Cyan
Write-Host "║                  v0.2.0 - Jarvis Next-Gen                      ║" -ForegroundColor Cyan
Write-Host "╚══════════════════════════════════════════════════════════════╝" -ForegroundColor Cyan
Write-Host ""

# ==================== HELPERS ====================
function Write-Step($msg) { Write-Host "▶ $msg" -ForegroundColor Green }
function Write-Info($msg) { Write-Host "  $msg" -ForegroundColor Gray }
function Write-Warn($msg) { Write-Host "  ⚠ $msg" -ForegroundColor Yellow }
function Write-Error($msg) { Write-Host "  ✗ $msg" -ForegroundColor Red }
function Write-Success($msg) { Write-Host "  ✓ $msg" -ForegroundColor Green }

function Test-Command($cmd) {
    try { $null = Get-Command $cmd -ErrorAction Stop; return $true }
    catch { return $false }
}

# ==================== 1. DETECT PYTHON ====================
Write-Step "Detectando Python..."
$python = $null
foreach ($candidate in @($PythonPath, "python3", "python", "py")) {
    if (Test-Command $candidate) {
        $version = & $candidate --version 2>$null
        if ($version -match "3\.(1[0-9]|[0-9])\.") {
            $python = $candidate
            Write-Success "Python encontrado: $version ($candidate)"
            break
        }
    }
}
if (-not $python) {
    Write-Error "Python 3.10+ no encontrado. Instala desde https://python.org"
    exit 1
}

# ==================== 2. DETECT NODE ====================
Write-Step "Detectando Node.js..."
$node = $null
if (Test-Command "node") {
    $version = node --version
    if ($version -match "v(\d+)") {
        $major = [int]$Matches[1]
        if ($major -ge 18) {
            $node = "node"
            Write-Success "Node.js encontrado: $version"
        } else {
            Write-Warn "Node.js $version detectado (se recomienda 18+)"
        }
    }
}
if (-not $node -and -not $NoFrontend) {
    Write-Warn "Node.js no encontrado. Frontend no se compilará."
    $NoFrontend = $true
}

# ==================== 3. CREATE VENV ====================
Write-Step "Creando entorno virtual..."
$venvDir = Join-Path $projectDir ".venv"
if (Test-Path $venvDir) {
    Write-Info "Entorno virtual ya existe, omitiendo..."
} else {
    & $python -m venv $venvDir | Out-Null
    Write-Success "Entorno virtual creado en .venv"
}

# ==================== 4. INSTALL PYTHON DEPS ====================
Write-Step "Instalando dependencias Python..."
$pip = Join-Path $venvDir "Scripts\pip.exe"
& $pip install --upgrade pip -q
& $pip install -r (Join-Path $projectDir "requirements.txt") -q
if ($DevMode) {
    & $pip install -e ".[dev]" -q
}
Write-Success "Dependencias Python instaladas"

# ==================== 5. GENERATE .env ====================
Write-Step "Configurando variables de entorno..."
$envExample = Join-Path $projectDir ".env.example"
$envFile = Join-Path $projectDir ".env"
if (Test-Path $envFile) {
    Write-Info ".env ya existe, omitiendo..."
} elseif (Test-Path $envExample) {
    Copy-Item $envExample $envFile -Force
    Write-Success ".env creado desde .env.example"
    Write-Warn "EDITA .env y agrega tu LLM_API_KEY de NVIDIA NIM"
} else {
    Write-Warn ".env.example no encontrado"
}

# ==================== 5b. CREATE PORCUPINE KEYWORDS DIR ====================
Write-Step "Configurando palabras clave de wake word..."
$keywordsDir = Join-Path $projectDir "core\voice\keywords"
if (-not (Test-Path $keywordsDir)) {
    New-Item -ItemType Directory -Path $keywordsDir | Out-Null
}
$ppnFile = Join-Path $keywordsDir "hey_jarvis.ppn"
if (-not (Test-Path $ppnFile)) {
    Write-Info "Creando placeholder para hey_jarvis.ppn"
    Write-Warn "DESCARGA hey_jarvis.ppn real desde https://console.picovoice.ai"
    "[PLACEHOLDER - Download real .ppn from Picovoice Console]" | Set-Content $ppnFile
}

# ==================== 6. BUILD FRONTEND ====================
if (-not $NoFrontend) {
    Write-Step "Compilando frontend React..."
    $frontendDir = Join-Path $projectDir "ui\web\frontend"
    if (Test-Path $frontendDir) {
        Push-Location $frontendDir
        if (-not (Test-Path "node_modules")) {
            Write-Info "Instalando dependencias npm..."
            npm install 2>&1 | Out-Null
        }
        Write-Info "Ejecutando build..."
        npm run build 2>&1 | Out-Null
        Pop-Location
        Write-Success "Frontend compilado en ui/web/frontend/dist"
    } else {
        Write-Warn "Directorio frontend no encontrado"
    }
}

# ==================== 7. CREATE SHORTCUTS ====================
if (-not $NoShortcuts) {
    Write-Step "Creando accesos directos..."
    try {
        $wshell = New-Object -ComObject WScript.Shell
        
        # Start Menu
        $startMenu = [Environment]::GetFolderPath("CommonStartMenu")
        $shortcutPath = Join-Path $startMenu "Programs\ASISTENTE_AI.lnk"
        $shortcut = $wshell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = (Join-Path $venvDir "Scripts\python.exe")
        $shortcut.Arguments = "main.py --mode gui"
        $shortcut.WorkingDirectory = $projectDir
        $shortcut.IconLocation = (Join-Path $projectDir "assets\icon.ico")
        $shortcut.Description = "ASISTENTE_AI - Tu asistente tipo Jarvis"
        $shortcut.Save()
        
        # Desktop
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shortcutPath2 = Join-Path $desktop "ASISTENTE_AI.lnk"
        $shortcut2 = $wshell.CreateShortcut($shortcutPath2)
        $shortcut2.TargetPath = (Join-Path $venvDir "Scripts\python.exe")
        $shortcut2.Arguments = "main.py --mode gui"
        $shortcut2.WorkingDirectory = $projectDir
        $shortcut2.Save()
        
        Write-Success "Accesos directos creados"
    } catch {
        Write-Warn "No se pudieron crear shortcuts (requiere permisos de admin para Start Menu común)"
    }
}

# ==================== 8. VERIFICATION ====================
Write-Step "Verificando instalación..."
$pythonExe = Join-Path $venvDir "Scripts\python.exe"
$testResult = & $pythonExe -c "import core; import plugins; print('OK')" 2>&1
if ($testResult -match "OK") {
    Write-Success "Importación de módulos OK"
} else {
    Write-Warn "Test de importación: $testResult"
}

Write-Host ""
Write-Host "╔══════════════════════════════════════════════════════════════╗" -ForegroundColor Cyan
Write-Host "║                    INSTALACIÓN COMPLETA                       ║" -ForegroundColor Cyan
Write-Host "╚══════════════════════════════════════════════════════════════╝" -ForegroundColor Cyan
Write-Host ""
Write-Host "PRÓXIMOS PASOS:" -ForegroundColor Yellow
Write-Host "  1. Edita .env y agrega tu LLM_API_KEY de NVIDIA NIM" -ForegroundColor White
Write-Host "  2. (Opcional) Descarga hey_jarvis.ppn de Picovoice Console" -ForegroundColor White
Write-Host "  3. Ejecuta: .venv\Scripts\python.exe main.py --mode gui" -ForegroundColor Green
Write-Host "  4. O usa el acceso directo 'ASISTENTE_AI' en Inicio/Escritorio" -ForegroundColor Green
Write-Host ""
Write-Host "COMANDOS ÚTILES:" -ForegroundColor Yellow
Write-Host "  CLI:        .venv\Scripts\python.exe main.py" -ForegroundColor White
Write-Host "  Voice:      .venv\Scripts\python.exe main.py --mode voice" -ForegroundColor White
Write-Host "  Web API:    .venv\Scripts\python.exe -m uvicorn ui.web.main:app --reload" -ForegroundColor White
Write-Host "  Frontend:   cd ui/web/frontend && npm run dev" -ForegroundColor White
Write-Host ""