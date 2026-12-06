"""Turn raw model output into short, human replies.

The language model occasionally answers with a tool-call JSON object instead of
natural language.  Those objects must never reach the HUD, so this module
detects them, converts them to a one-line confirmation and keeps ordinary
answers short.
"""

from __future__ import annotations

import json
import re
from typing import Any

_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MARKDOWN_MARKS = re.compile(r"[*_~`]+")
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
_MULTISPACE = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

_READ_TOOLS = {
    "system_status": "Revisé el estado del equipo.",
    "get_system_info": "Revisé el estado del equipo.",
    "recent_files": "Revisé los archivos recientes.",
    "search_files": "Busqué los archivos.",
    "current_activity": "Revisé la actividad reciente.",
    "pc_changes": "Revisé los cambios del equipo.",
    "installed_software": "Revisé el software instalado.",
    "recall_notes": "Revisé tus notas.",
    "remember": "Lo recordaré.",
    "screenshot": "Tomé una captura.",
    "type_text": "Escribí el texto.",
    "press_keys": "Envié las teclas.",
    "move_mouse": "Moví el cursor.",
    "click": "Hice clic.",
    "scroll": "Desplacé la vista.",
    "open_url": "Abrí el enlace.",
    "open_path": "Abrí el archivo.",
    "generate_plugin": "Guardé el plugin para que lo revises.",
}

_OPEN_TOOLS = frozenset({"open_app", "open_application", "launch_app", "launch_application"})
_FINISH_TOOLS = frozenset({"finish", "done"})


def _json_objects(text: str) -> list[str]:
    """Return JSON-looking substrings found in a model response."""
    stripped = text.strip()
    candidates: list[str] = []
    for match in _JSON_FENCE.finditer(stripped):
        candidates.append(match.group(1))
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])
    return candidates


def extract_action_data(text: str) -> dict[str, Any] | None:
    """Return a tool-call object if the response is one, otherwise ``None``."""
    for candidate in _json_objects(text):
        try:
            data = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and ({"action", "tool"} & data.keys()):
            return data
    return None


def looks_like_action_json(text: str) -> bool:
    """Whether the response is a raw tool call instead of human text."""
    return extract_action_data(text) is not None


def is_pure_action_json(text: str) -> bool:
    """Whether the whole response is one action object (optionally fenced)."""
    stripped = str(text or "").strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return False
    return extract_action_data(stripped) is not None


def _app_name(args: dict[str, Any]) -> str:
    for key in ("name", "app", "application", "target"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().strip("\"'")
    return ""


def describe_action(action: str, args: dict[str, Any] | None = None) -> str:
    """Describe an executed action in one short sentence."""
    name = str(action).strip().casefold()
    payload = args or {}
    if name in _FINISH_TOOLS:
        answer = str(payload.get("answer", "")).strip()
        return shorten_reply(answer) if answer else "Listo."
    if name in _OPEN_TOOLS:
        app = _app_name(payload)
        return f"Abrí {app}." if app else "Abrí la aplicación."
    return _READ_TOOLS.get(name, "Listo.")


def describe_action_failure(action: str, args: dict[str, Any] | None = None) -> str:
    """Describe a failed action without leaking raw errors or JSON."""
    name = str(action).strip().casefold()
    payload = args or {}
    if name in _OPEN_TOOLS:
        app = _app_name(payload)
        return f"No encontré {app}." if app else "No encontré esa aplicación."
    if name == "open_path":
        return "No encontré ese archivo."
    if name == "open_url":
        return "No pude abrir el enlace."
    return "No pude completarlo."


def clean_text(text: str) -> str:
    """Remove markdown noise and collapse whitespace."""
    cleaned = _CODE_FENCE.sub(" ", str(text or ""))
    cleaned = _MARKDOWN_LINK.sub(r"\1", cleaned)
    cleaned = _MARKDOWN_MARKS.sub("", cleaned)
    cleaned = _URL.sub("", cleaned)
    cleaned = _JSON_BLOCK.sub(" ", cleaned)
    return _MULTISPACE.sub(" ", cleaned).strip()


def shorten_reply(
    text: str,
    *,
    max_chars: int = 280,
    max_sentences: int = 2,
) -> str:
    """Keep the first sentences of a reply inside a character budget."""
    cleaned = _MULTISPACE.sub(" ", str(text or "")).strip()
    if not cleaned:
        return ""

    sentences = [part.strip() for part in _SENTENCE_SPLIT.split(cleaned) if part.strip()]
    if not sentences:
        return cleaned

    selected: list[str] = []
    used = 0
    for sentence in sentences:
        if len(selected) >= max_sentences:
            break
        if selected and used + len(sentence) + 1 > max_chars:
            break
        selected.append(sentence)
        used += len(sentence) + 1

    result = " ".join(selected).strip() or cleaned
    truncated = len(selected) < len(sentences)
    if len(result) > max_chars:
        cut = result[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:-")
        result = f"{cut}…"
    elif truncated and not result.endswith(("…", ".", "!", "?")):
        result = f"{result}…"
    return result


def finalize_reply(
    text: str,
    *,
    max_chars: int = 280,
    max_sentences: int = 2,
) -> str:
    """Convert any model output into a short, safe reply for the UI."""
    if is_pure_action_json(text):
        data = extract_action_data(text)
        if data is not None:
            action = str(data.get("action") or data.get("tool") or "").strip()
            args = data.get("args")
            if not isinstance(args, dict):
                args = {}
            return describe_action(action, args)
    cleaned = clean_text(text)
    return shorten_reply(cleaned, max_chars=max_chars, max_sentences=max_sentences) or "Listo."
