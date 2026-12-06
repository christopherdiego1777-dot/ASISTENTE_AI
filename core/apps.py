"""Resolve installed applications by friendly name and launch them quickly.

The resolver understands Spanish and English aliases, Windows ``App Paths``
registry entries, Start Menu shortcuts, common install folders and ``PATH``.
It returns a short, human confirmation so the UI never shows raw commands.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

_WINDOWS = sys.platform == "win32"
_DARWIN = sys.platform == "darwin"
_UNSAFE = re.compile(r"[;&|<>$`\r\n]")
_LAUNCH_VERBS = re.compile(
    r"^(?:abre(?:me)?|abrir|open|lanza(?:r)?|launch|inicia(?:r)?|start|ejecuta(?:r)?|run|pon(?:me)?)\s+",
    re.IGNORECASE,
)
_ARTICLES = re.compile(r"^(?:el|la|los|las|un|una|the|my|mi)\s+", re.IGNORECASE)
_APP_NOISE = re.compile(r"^(?:app|aplicacion|programa|application|program)\s+", re.IGNORECASE)
_FILE_NOISE = re.compile(r"^(?:archivo|fichero|carpeta|folder|file)\s+", re.IGNORECASE)
_SKIP_SHORTCUTS = ("uninstall", "desinstalar", "readme", "help", "website", "ayuda")
_BROWSER_KEYS = frozenset({"chrome", "edge", "firefox", "opera", "vivaldi", "brave"})

_HOME_FOLDERS = {
    "descargas": "Downloads",
    "downloads": "Downloads",
    "documentos": "Documents",
    "documents": "Documents",
    "escritorio": "Desktop",
    "desktop": "Desktop",
    "imagenes": "Pictures",
    "pictures": "Pictures",
    "musica": "Music",
    "music": "Music",
    "videos": "Videos",
    "favoritos": "Favorites",
}


@dataclass(frozen=True, slots=True)
class AppSpec:
    """How one known application is named and where it may live."""

    display: str
    windows: tuple[str, ...] = ()
    windows_paths: tuple[str, ...] = ()
    macos: tuple[str, ...] = ()
    linux: tuple[str, ...] = ()
    protocols: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedApp:
    """A launchable target: an executable, a shortcut or a protocol."""

    key: str
    display: str
    target: str


APP_ALIASES: dict[str, str] = {
    # System basics
    "calc": "calculator",
    "calculator": "calculator",
    "calculadora": "calculator",
    "calculadora cientifica": "calculator",
    "notepad": "notepad",
    "bloc": "notepad",
    "bloc de notas": "notepad",
    "editor": "notepad",
    "notes": "notepad",
    "notas": "notepad",
    "files": "files",
    "archivos": "files",
    "explorer": "files",
    "explorador": "files",
    "explorador de archivos": "files",
    "file explorer": "files",
    "mis archivos": "files",
    "terminal": "terminal",
    "consola": "terminal",
    "cmd": "terminal",
    "command prompt": "terminal",
    "simbolo del sistema": "terminal",
    "powershell": "powershell",
    "power shell": "powershell",
    "git bash": "gitbash",
    "configuracion": "settings",
    "settings": "settings",
    "ajustes": "settings",
    "configuracion de windows": "settings",
    "panel de control": "controlpanel",
    "control panel": "controlpanel",
    "administrador de tareas": "taskmanager",
    "task manager": "taskmanager",
    "taskmgr": "taskmanager",
    "paint": "paint",
    "mspaint": "paint",
    "pintura": "paint",
    "snipping tool": "snip",
    "recortes": "snip",
    "captura y recorte": "snip",
    "store": "store",
    "microsoft store": "store",
    "tienda": "store",
    "reloj": "clock",
    "clock": "clock",
    "alarma": "clock",
    "calendario": "calendar",
    "calendar": "calendar",
    "mapas": "maps",
    "maps": "maps",
    "reproductor multimedia": "mediaplayer",
    "media player": "mediaplayer",
    "grabadora de voz": "soundrecorder",
    "voice recorder": "soundrecorder",
    "xbox": "xbox",
    # Browsers
    "browser": "browser",
    "navegador": "browser",
    "navegador web": "browser",
    "internet": "browser",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "brave": "brave",
    "brave browser": "brave",
    "opera": "opera",
    "vivaldi": "vivaldi",
    # Office
    "word": "word",
    "microsoft word": "word",
    "winword": "word",
    "excel": "excel",
    "microsoft excel": "excel",
    "powerpoint": "powerpoint",
    "power point": "powerpoint",
    "ppt": "powerpoint",
    "outlook": "outlook",
    "correo": "outlook",
    "mail": "outlook",
    "onenote": "onenote",
    "one note": "onenote",
    "teams": "teams",
    "microsoft teams": "teams",
    "access": "access",
    "publisher": "publisher",
    # Communication
    "whatsapp": "whatsapp",
    "wasap": "whatsapp",
    "wsp": "whatsapp",
    "telegram": "telegram",
    "discord": "discord",
    "slack": "slack",
    "zoom": "zoom",
    "skype": "skype",
    # Media
    "spotify": "spotify",
    "vlc": "vlc",
    "reproductor vlc": "vlc",
    "obs": "obs",
    "obs studio": "obs",
    "capcut": "capcut",
    "photos": "photos",
    "fotos": "photos",
    "camera": "camera",
    "camara": "camera",
    # Gaming
    "steam": "steam",
    "epic": "epic",
    "epic games": "epic",
    "riot": "riot",
    "riot client": "riot",
    "minecraft": "minecraft",
    # Development
    "vscode": "vscode",
    "vs code": "vscode",
    "visual studio code": "vscode",
    "code": "vscode",
    "codigo": "vscode",
    "visual studio": "visualstudio",
    "github desktop": "githubdesktop",
    "postman": "postman",
    "docker": "docker",
    "docker desktop": "docker",
}


APP_CATALOG: dict[str, AppSpec] = {
    "calculator": AppSpec(
        "la calculadora",
        windows=("calc.exe",),
        macos=("Calculator",),
        linux=("gnome-calculator", "kcalc", "xcalc"),
    ),
    "notepad": AppSpec(
        "el bloc de notas",
        windows=("notepad.exe",),
        macos=("TextEdit",),
        linux=("gedit", "kate", "mousepad", "xed"),
    ),
    "files": AppSpec(
        "el explorador de archivos",
        windows=("explorer.exe",),
        macos=("Finder",),
        linux=("nautilus", "thunar", "dolphin"),
    ),
    "terminal": AppSpec(
        "la terminal",
        windows=("wt.exe", "powershell.exe", "cmd.exe"),
        macos=("Terminal",),
        linux=("gnome-terminal", "konsole", "xterm"),
    ),
    "powershell": AppSpec(
        "PowerShell",
        windows=("powershell.exe", "pwsh.exe"),
        macos=("Terminal",),
        linux=("pwsh",),
    ),
    "gitbash": AppSpec(
        "Git Bash",
        windows=("git-bash.exe",),
        windows_paths=(r"Git\git-bash.exe",),
        macos=("Terminal",),
        linux=("bash",),
    ),
    "browser": AppSpec(
        "el navegador",
        windows=("msedge.exe", "chrome.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe"),
        macos=("Safari", "Google Chrome", "Firefox"),
        linux=("xdg-open",),
    ),
    "chrome": AppSpec(
        "Chrome",
        windows=("chrome.exe",),
        windows_paths=(r"Google\Chrome\Application\chrome.exe",),
        macos=("Google Chrome",),
        linux=("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
    ),
    "edge": AppSpec(
        "Microsoft Edge",
        windows=("msedge.exe",),
        windows_paths=(r"Microsoft\Edge\Application\msedge.exe",),
        macos=("Microsoft Edge",),
        linux=("microsoft-edge", "microsoft-edge-stable"),
    ),
    "firefox": AppSpec(
        "Firefox",
        windows=("firefox.exe",),
        windows_paths=(r"Mozilla Firefox\firefox.exe",),
        macos=("Firefox",),
        linux=("firefox",),
    ),
    "brave": AppSpec(
        "Brave",
        windows=("brave.exe",),
        windows_paths=(r"BraveSoftware\Brave-Browser\Application\brave.exe",),
        macos=("Brave Browser",),
        linux=("brave-browser", "brave"),
    ),
    "opera": AppSpec(
        "Opera",
        windows=("opera.exe",),
        windows_paths=(r"Programs\Opera\opera.exe",),
        macos=("Opera",),
        linux=("opera",),
    ),
    "vivaldi": AppSpec(
        "Vivaldi",
        windows=("vivaldi.exe",),
        windows_paths=(r"Vivaldi\Application\vivaldi.exe",),
        macos=("Vivaldi",),
        linux=("vivaldi",),
    ),
    "word": AppSpec(
        "Word",
        windows=("winword.exe",),
        macos=("Microsoft Word",),
        linux=("libreoffice", "soffice"),
    ),
    "excel": AppSpec(
        "Excel",
        windows=("excel.exe",),
        macos=("Microsoft Excel",),
        linux=("libreoffice", "soffice"),
    ),
    "powerpoint": AppSpec(
        "PowerPoint",
        windows=("powerpnt.exe",),
        macos=("Microsoft PowerPoint",),
        linux=("libreoffice", "soffice"),
    ),
    "outlook": AppSpec(
        "Outlook",
        windows=("outlook.exe",),
        macos=("Microsoft Outlook",),
        linux=("thunderbird",),
    ),
    "onenote": AppSpec(
        "OneNote",
        windows=("onenote.exe",),
        macos=("Microsoft OneNote",),
        linux=(),
    ),
    "teams": AppSpec(
        "Teams",
        windows=("ms-teams.exe", "teams.exe"),
        windows_paths=(r"Microsoft\Teams\current\Teams.exe",),
        macos=("Microsoft Teams",),
        linux=("teams",),
    ),
    "access": AppSpec("Access", windows=("msaccess.exe",), macos=("Microsoft Access",)),
    "publisher": AppSpec("Publisher", windows=("mspub.exe",), macos=("Microsoft Publisher",)),
    "whatsapp": AppSpec(
        "WhatsApp",
        windows=("WhatsApp.exe",),
        windows_paths=(r"WhatsApp\WhatsApp.exe",),
        macos=("WhatsApp",),
        linux=("whatsapp-for-linux",),
    ),
    "telegram": AppSpec(
        "Telegram",
        windows=("Telegram.exe",),
        windows_paths=(r"Telegram Desktop\Telegram.exe",),
        macos=("Telegram",),
        linux=("telegram-desktop", "telegram"),
    ),
    "discord": AppSpec(
        "Discord",
        windows=("Discord.exe",),
        windows_paths=(r"Discord\Update.exe",),
        macos=("Discord",),
        linux=("discord",),
    ),
    "slack": AppSpec(
        "Slack",
        windows=("slack.exe",),
        windows_paths=(r"slack\slack.exe",),
        macos=("Slack",),
        linux=("slack",),
    ),
    "zoom": AppSpec(
        "Zoom",
        windows=("Zoom.exe",),
        windows_paths=(r"Zoom\bin\Zoom.exe",),
        macos=("zoom.us",),
        linux=("zoom",),
    ),
    "skype": AppSpec(
        "Skype",
        windows=("Skype.exe",),
        windows_paths=(r"Microsoft\Skype for Desktop\Skype.exe",),
        macos=("Skype",),
        linux=("skype",),
    ),
    "spotify": AppSpec(
        "Spotify",
        windows=("Spotify.exe",),
        windows_paths=(r"Spotify\Spotify.exe",),
        macos=("Spotify",),
        linux=("spotify",),
    ),
    "vlc": AppSpec(
        "VLC",
        windows=("vlc.exe",),
        windows_paths=(r"VideoLAN\VLC\vlc.exe",),
        macos=("VLC",),
        linux=("vlc",),
    ),
    "obs": AppSpec(
        "OBS Studio",
        windows=("obs64.exe",),
        windows_paths=(r"obs-studio\bin\64bit\obs64.exe",),
        macos=("OBS",),
        linux=("obs",),
    ),
    "capcut": AppSpec("CapCut", windows=("CapCut.exe",), macos=("CapCut",)),
    "photos": AppSpec("Fotos", windows=("ms-photos:",), protocols=("ms-photos:",), macos=("Photos",)),
    "camera": AppSpec("Cámara", windows=("microsoft.windows.camera:",), protocols=("microsoft.windows.camera:",), macos=("Photo Booth",)),
    "steam": AppSpec(
        "Steam",
        windows=("steam.exe",),
        windows_paths=(r"Steam\steam.exe",),
        macos=("Steam",),
        linux=("steam",),
    ),
    "epic": AppSpec(
        "Epic Games",
        windows=("EpicGamesLauncher.exe",),
        windows_paths=(r"Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",),
        macos=("Epic Games Launcher",),
        linux=("legendary",),
    ),
    "riot": AppSpec(
        "Riot Client",
        windows=("RiotClientServices.exe",),
        windows_paths=(r"Riot Games\Riot Client\RiotClientServices.exe",),
        macos=("Riot Client",),
    ),
    "minecraft": AppSpec(
        "Minecraft",
        windows=("MinecraftLauncher.exe",),
        windows_paths=(r"Minecraft Launcher\MinecraftLauncher.exe",),
        macos=("Minecraft",),
    ),
    "vscode": AppSpec(
        "Visual Studio Code",
        windows=("Code.exe", "code.cmd"),
        windows_paths=(r"Microsoft VS Code\Code.exe",),
        macos=("Visual Studio Code",),
        linux=("code", "codium"),
    ),
    "visualstudio": AppSpec(
        "Visual Studio",
        windows=("devenv.exe",),
        windows_paths=(r"Microsoft Visual Studio\2022\Community\Common7\IDE\devenv.exe",),
        macos=("Visual Studio",),
    ),
    "githubdesktop": AppSpec(
        "GitHub Desktop",
        windows=("GitHubDesktop.exe",),
        windows_paths=(r"GitHubDesktop\GitHubDesktop.exe",),
        macos=("GitHub Desktop",),
        linux=("github-desktop",),
    ),
    "postman": AppSpec(
        "Postman",
        windows=("Postman.exe",),
        windows_paths=(r"Postman\Postman.exe",),
        macos=("Postman",),
        linux=("postman",),
    ),
    "docker": AppSpec(
        "Docker Desktop",
        windows=("Docker Desktop.exe",),
        windows_paths=(r"Docker\Docker\Docker Desktop.exe",),
        macos=("Docker",),
        linux=("docker-desktop",),
    ),
    "settings": AppSpec(
        "Configuración",
        windows=("ms-settings:",),
        protocols=("ms-settings:",),
        macos=("System Settings",),
        linux=("gnome-control-center", "systemsettings"),
    ),
    "controlpanel": AppSpec(
        "el Panel de control",
        windows=("control.exe",),
        macos=("System Settings",),
        linux=("gnome-control-center",),
    ),
    "taskmanager": AppSpec(
        "el Administrador de tareas",
        windows=("taskmgr.exe",),
        macos=("Activity Monitor",),
        linux=("gnome-system-monitor",),
    ),
    "paint": AppSpec(
        "Paint",
        windows=("mspaint.exe",),
        macos=("Preview",),
        linux=("krita", "gimp"),
    ),
    "snip": AppSpec(
        "Recortes",
        windows=("SnippingTool.exe", "ms-screenclip:"),
        protocols=("ms-screenclip:",),
        macos=("Screenshot",),
    ),
    "store": AppSpec(
        "Microsoft Store",
        windows=("ms-windows-store:",),
        protocols=("ms-windows-store:",),
    ),
    "clock": AppSpec(
        "Reloj",
        windows=("ms-clock:",),
        protocols=("ms-clock:",),
    ),
    "calendar": AppSpec(
        "Calendario",
        windows=("outlookcal:",),
        protocols=("outlookcal:",),
    ),
    "maps": AppSpec(
        "Mapas",
        windows=("bingmaps:",),
        protocols=("bingmaps:",),
    ),
    "mediaplayer": AppSpec(
        "Reproductor multimedia",
        windows=("wmplayer.exe",),
        macos=("QuickTime Player",),
        linux=("vlc",),
    ),
    "soundrecorder": AppSpec(
        "Grabadora de voz",
        windows=("SoundRecorder.exe",),
        macos=("Voice Memos",),
    ),
    "xbox": AppSpec(
        "Xbox",
        windows=("ms-gamingoverlay:",),
        protocols=("ms-gamingoverlay:",),
    ),
}


def normalize_app_name(value: str) -> str:
    """Lowercase, strip accents and collapse separators for matching."""
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    without_separators = re.sub(r"[_\-]+", " ", without_marks)
    return re.sub(r"\s+", " ", without_separators).strip()


def strip_launch_verb(value: str) -> str:
    """Remove a leading launch verb and article from a user request."""
    text = str(value).strip().strip("\"'")
    text = _LAUNCH_VERBS.sub("", text, count=1)
    text = _ARTICLES.sub("", text, count=1)
    text = _APP_NOISE.sub("", text, count=1)
    return text.strip().strip("\"'")


def _strip_file_noise(value: str) -> str:
    text = _ARTICLES.sub("", value.strip(), count=1)
    text = _FILE_NOISE.sub("", text, count=1)
    return text.strip().strip("\"'")


def _windows_roots() -> tuple[Path, ...]:
    roots: list[Path] = []
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LocalAppData", "AppData"):
        value = os.environ.get(variable)
        if value:
            roots.append(Path(value))
    return tuple(dict.fromkeys(roots))


@lru_cache(maxsize=1)
def _start_menu_index() -> dict[str, Path]:
    """Index Start Menu shortcuts by normalized name (built once per process)."""
    if not _WINDOWS:
        return {}
    roots: list[Path] = []
    program_data = os.environ.get("PROGRAMDATA")
    appdata = os.environ.get("APPDATA")
    if program_data:
        roots.append(Path(program_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    index: dict[str, Path] = {}
    for root in roots:
        if not root.is_dir():
            continue
        try:
            links = list(root.rglob("*.lnk"))
        except OSError:
            continue
        for link in links:
            stem = normalize_app_name(link.stem)
            if not stem or any(bad in stem for bad in _SKIP_SHORTCUTS):
                continue
            key = APP_ALIASES.get(stem)
            if key is not None:
                index.setdefault(key, link)
            index.setdefault(stem, link)
    return index


def _registry_app_path(name: str) -> Path | None:
    """Look up ``App Paths`` for an executable name in the Windows registry."""
    if not _WINDOWS:
        return None
    try:
        import winreg
    except ImportError:  # pragma: no cover - only on non-Windows
        return None
    executable = name if name.casefold().endswith(".exe") else f"{name}.exe"
    subkey = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{executable}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if not value:
            continue
        candidate = Path(str(value).strip().strip('"'))
        if candidate.exists():
            return candidate
    return None


@lru_cache(maxsize=1)
def _start_apps_index() -> dict[str, str]:
    """Index Microsoft Store apps exposed through ``Get-StartApps``."""
    if not _WINDOWS:
        return {}
    import json

    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if completed.returncode != 0 or not completed.stdout.strip():
        return {}
    try:
        data = json.loads(completed.stdout)
    except ValueError:
        return {}
    entries = data if isinstance(data, list) else [data]
    index: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = normalize_app_name(str(entry.get("Name", "")))
        app_id = str(entry.get("AppID", "")).strip()
        # Store apps use ``PackageFamily!App``; plain paths are handled earlier.
        if not name or "!" not in app_id:
            continue
        key = APP_ALIASES.get(name)
        if key is not None:
            index.setdefault(key, app_id)
        index.setdefault(name, app_id)
    return index


def _resolve_windows(spec: AppSpec, key: str) -> str | None:
    for protocol in spec.protocols:
        return protocol

    for name in spec.windows:
        if os.path.isabs(name) and Path(name).exists():
            return name
        found = shutil.which(name)
        if found:
            return found
        if not name.casefold().endswith((".exe", ".cmd", ".bat", ":")):
            found = shutil.which(f"{name}.exe")
            if found:
                return found
        registry = _registry_app_path(name)
        if registry is not None:
            return str(registry)

    for relative in spec.windows_paths:
        for root in _windows_roots():
            candidate = root / relative
            if candidate.exists():
                return str(candidate)

    index = _start_menu_index()
    lookups = [key, *(normalize_app_name(name) for name in spec.windows), normalize_app_name(spec.display)]
    for needle in lookups:
        shortcut = index.get(needle)
        if shortcut is not None:
            return str(shortcut)
    for stem, shortcut in index.items():
        if key and (key in stem or stem in key):
            return str(shortcut)

    start_apps = _start_apps_index()
    for needle in lookups:
        app_id = start_apps.get(needle)
        if app_id is not None:
            return f"shell:AppsFolder\\{app_id}"
    for name, app_id in start_apps.items():
        if key and (key in name or name in key):
            return f"shell:AppsFolder\\{app_id}"

    return None


def _resolve_posix(spec: AppSpec, key: str) -> str | None:
    if _DARWIN:
        for name in spec.macos:
            candidate = Path("/Applications") / f"{name}.app"
            if candidate.exists():
                return str(candidate)
        return None
    for name in spec.linux:
        found = shutil.which(name)
        if found:
            return found
    return None


def _resolve_freeform(name: str) -> str | None:
    """Best-effort resolution for an app that is not in the catalog."""
    normalized = normalize_app_name(name)
    if not normalized:
        return None
    if _WINDOWS:
        found = shutil.which(name)
        if found:
            return found
        if not name.casefold().endswith((".exe", ".cmd", ".bat")):
            found = shutil.which(f"{name}.exe")
            if found:
                return found
        registry = _registry_app_path(name)
        if registry is not None:
            return str(registry)
        index = _start_menu_index()
        shortcut = index.get(normalized)
        if shortcut is not None:
            return str(shortcut)
        for stem, candidate in index.items():
            if normalized in stem or stem in normalized:
                return str(candidate)
        start_apps = _start_apps_index()
        app_id = start_apps.get(normalized)
        if app_id is not None:
            return f"shell:AppsFolder\\{app_id}"
        for stem, candidate_id in start_apps.items():
            if normalized in stem or stem in normalized:
                return f"shell:AppsFolder\\{candidate_id}"
        return None
    found = shutil.which(name)
    return found


def find_alias(value: str) -> str | None:
    """Return the catalog key for a friendly app name, or ``None``."""
    normalized = normalize_app_name(value)
    key = APP_ALIASES.get(normalized)
    if key is not None:
        return key
    best: tuple[int, str] | None = None
    for alias, alias_key in APP_ALIASES.items():
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized) and (
            best is None or len(alias) > best[0]
        ):
            best = (len(alias), alias_key)
    return best[1] if best is not None else None


def resolve_application(name: str) -> ResolvedApp | None:
    """Resolve a friendly app name to a launchable target, or ``None``."""
    cleaned = strip_launch_verb(name)
    if not cleaned or _UNSAFE.search(cleaned):
        return None

    normalized = normalize_app_name(cleaned)
    key = find_alias(cleaned)

    if key is not None and key in APP_CATALOG:
        spec = APP_CATALOG[key]
        target = _resolve_posix(spec, key) if not _WINDOWS else _resolve_windows(spec, key)
        if target is not None:
            return ResolvedApp(key, spec.display, target)
        if key in _BROWSER_KEYS:
            fallback = APP_CATALOG["browser"]
            target = (
                _resolve_posix(fallback, "browser")
                if not _WINDOWS
                else _resolve_windows(fallback, "browser")
            )
            if target is not None:
                return ResolvedApp("browser", fallback.display, target)
        return None

    target = _resolve_freeform(cleaned)
    if target is not None:
        return ResolvedApp(normalized or cleaned, cleaned, target)
    return None


def existing_path(value: str) -> Path | None:
    """Return an existing file or folder for a user-supplied path-like value."""
    cleaned = _strip_file_noise(value)
    candidates = [cleaned, value.strip().strip("\"'")]
    folder = _HOME_FOLDERS.get(normalize_app_name(cleaned))
    if folder:
        candidates.insert(0, folder)
    for candidate in candidates:
        if not candidate:
            continue
        expanded = os.path.expandvars(candidate)
        path = Path(expanded).expanduser()
        if path.exists():
            return path
        home_path = Path.home() / expanded
        if home_path.exists():
            return home_path
    return None


def launch_resolved(app: ResolvedApp) -> None:
    """Launch a resolved target without blocking the assistant."""
    target = app.target
    if _WINDOWS:
        startfile = getattr(os, "startfile", None)
        if startfile is None:  # pragma: no cover - defensive
            raise OSError("os.startfile is not available")
        startfile(target)
        return
    if _DARWIN:
        subprocess.Popen(
            ["open", target],
            cwd=Path.home(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return
    subprocess.Popen(
        [target],
        cwd=Path.home(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def open_application(name: str) -> str:
    """Resolve and open an application, returning a short confirmation."""
    app = resolve_application(name)
    if app is None:
        raise ValueError(f"I could not find the application '{name}'")
    try:
        launch_resolved(app)
    except OSError as exc:
        raise ValueError(f"I could not launch the application '{name}'") from exc
    logger.info("Launched %s from %s", app.display, app.target)
    return f"Abrí {app.display}."


def open_path(path: Path) -> str:
    """Open a file or folder and return a short confirmation."""
    target = Path(path).expanduser()
    if not target.exists():
        raise ValueError(f"the path does not exist: {target}")
    if _WINDOWS:
        startfile = getattr(os, "startfile", None)
        if startfile is None:  # pragma: no cover - defensive
            raise OSError("os.startfile is not available")
        startfile(str(target))
    elif _DARWIN:
        subprocess.Popen(
            ["open", str(target)],
            cwd=Path.home(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        subprocess.Popen(
            ["xdg-open", str(target)],
            cwd=Path.home(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    logger.info("Opened path %s", target)
    return f"Abrí {target.name or target}."
