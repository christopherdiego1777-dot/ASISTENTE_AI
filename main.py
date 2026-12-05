#!/usr/bin/env python3
"""ASISTENTE_AI entry point for CLI, voice and desktop GUI sessions."""

from __future__ import annotations

import argparse
import json
import logging
import queue
import signal
import sys
import threading
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.config import Settings, get_settings
from core.llm_client import LLMClient, LLMError
from core.memory import ConversationStore, ContextManager
from core.plugin_manager import PluginManager
from core.voice_engine import VoiceEngine
from plugins.base_plugin import normalize_text

logger = logging.getLogger("asistente_ai")

_EXIT_COMMANDS = frozenset({"exit", "quit", "salir", "adios", "goodbye"})


class JsonFormatter(logging.Formatter):
    """Render log records as single-line JSON for the rotating log file."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class Assistant:
    """Coordinate plugin routing, memory, and remote LLM fallback for one session."""

    def __init__(
        self,
        settings: Settings,
        plugins: PluginManager,
        llm: LLMClient,
        conversation_store: ConversationStore,
        conversation_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._plugins = plugins
        self._llm = llm
        self._conversation_store = conversation_store
        self._conversation_id = conversation_id or str(uuid.uuid4())[:8]
        self._context_manager = ContextManager(
            conversation_store,
            max_tokens=settings.llm_max_tokens * 4,  # rough token budget
            reserve_tokens=1000,
            system_prompt=(
                f"You are {settings.assistant_name}, a concise desktop assistant running locally. "
                "Answer in the user's language and keep responses brief. Do not claim to have "
                "executed system actions, because local plugins handle those requests."
            ),
        )
        self._system_prompt = self._context_manager._system_prompt

    @property
    def conversation_id(self) -> str:
        return self._conversation_id

    def respond(self, query: str) -> str:
        """Resolve a query through local plugins first, then the LLM backend with memory."""
        cleaned = query.strip()
        if not cleaned:
            return "Please provide a request."

        # Try local plugins first
        plugin_result = self._plugins.execute(cleaned)
        if plugin_result is not None:
            # Store the interaction in memory
            self._conversation_store.add_message(
                self._conversation_id, "user", cleaned
            )
            self._conversation_store.add_message(
                self._conversation_id, "assistant", plugin_result.message
            )
            return plugin_result.message

        if not self._llm.is_configured:
            logger.warning("No plugin matched the query and the LLM client is not configured")
            return (
                "No local plugin handled this request and the LLM backend is not configured. "
                "Set LLM_API_KEY in the .env file to enable remote answers."
            )

        try:
            # Build context with conversation history
            messages = self._context_manager.build_context(
                self._conversation_id, cleaned
            )
            # Use streaming internally, collect for sync response
            response = self._llm.stream_complete_sync(
                cleaned,
                system_prompt=messages[0]["content"] if messages and messages[0]["role"] == "system" else self._system_prompt,
                history=[
                    type("ChatMessage", (), {"role": m["role"], "content": m["content"]})()
                    for m in messages[1:-1]  # exclude system and current query
                ],
            )

            # Store the interaction in memory
            self._conversation_store.add_message(
                self._conversation_id, "user", cleaned
            )
            self._conversation_store.add_message(
                self._conversation_id, "assistant", response
            )

            return response
        except LLMError as exc:
            logger.error("LLM completion failed: %s", exc)
            return "The language model is currently unavailable. Check the logs and try again."

    def respond_streaming(self, query: str):
        """Stream response for real-time UI updates."""
        cleaned = query.strip()
        if not cleaned:
            yield "Please provide a request."
            return

        plugin_result = self._plugins.execute(cleaned)
        if plugin_result is not None:
            self._conversation_store.add_message(
                self._conversation_id, "user", cleaned
            )
            self._conversation_store.add_message(
                self._conversation_id, "assistant", plugin_result.message
            )
            yield plugin_result.message
            return

        if not self._llm.is_configured:
            yield (
                "No local plugin handled this request and the LLM backend is not configured. "
                "Set LLM_API_KEY in the .env file to enable remote answers."
            )
            return

        try:
            messages = self._context_manager.build_context(
                self._conversation_id, cleaned
            )
            system_prompt = messages[0]["content"] if messages and messages[0]["role"] == "system" else self._system_prompt
            history = [
                type("ChatMessage", (), {"role": m["role"], "content": m["content"]})()
                for m in messages[1:-1]
            ]

            full_response = []
            async def collect_chunks():
                async for chunk in self._llm.stream_complete(
                    cleaned,
                    system_prompt=system_prompt,
                    history=history,
                ):
                    full_response.append(chunk)
                    yield chunk

            # Use sync wrapper for now - in real async UI would use async directly
            for chunk in self._llm.stream_complete_sync(
                cleaned,
                system_prompt=system_prompt,
                history=history,
            ):
                yield chunk

            response = "".join(full_response) if full_response else ""

            if response:
                self._conversation_store.add_message(
                    self._conversation_id, "user", cleaned
                )
                self._conversation_store.add_message(
                    self._conversation_id, "assistant", response
                )

        except LLMError as exc:
            logger.error("LLM completion failed: %s", exc)
            yield "The language model is currently unavailable. Check the logs and try again."


class AssistantWindow:
    """Tkinter desktop interface that delegates work to an Assistant instance."""

    def __init__(
        self,
        assistant: Assistant,
        settings: Settings,
        voice: VoiceEngine,
        stop_event: threading.Event,
    ) -> None:
        self._assistant = assistant
        self._settings = settings
        self._voice = voice
        self._stop_event = stop_event
        self._results: queue.Queue[tuple[str, str]] = queue.Queue()
        self._root: Any = None
        self._transcript: Any = None
        self._entry: Any = None
        self._status: Any = None
        self._speak_replies: Any = None
        self._busy = False

    def run(self) -> None:
        """Create the window and block until the user closes it."""
        import tkinter as tk
        from tkinter import scrolledtext

        root = tk.Tk()
        root.title(f"{self._settings.assistant_name} - ASISTENTE_AI")
        root.geometry("880x600")
        root.minsize(640, 420)
        self._root = root

        transcript = scrolledtext.ScrolledText(root, wrap="word", state="disabled", padx=12, pady=12)
        transcript.pack(fill="both", expand=True, padx=12, pady=(12, 6))
        self._transcript = transcript

        controls = tk.Frame(root)
        controls.pack(fill="x", padx=12, pady=(0, 6))
        entry = tk.Entry(controls)
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        entry.bind("<Return>", self._submit)
        self._entry = entry
        send_button = tk.Button(controls, text="Send", command=self._submit)
        send_button.pack(side="left", padx=(8, 0))

        footer = tk.Frame(root)
        footer.pack(fill="x", padx=12, pady=(0, 12))
        status = tk.Label(footer, text="Ready", anchor="w")
        status.pack(side="left")
        self._status = status
        speak_var = tk.BooleanVar(value=self._settings.voice_enabled and self._voice.can_speak)
        speak_check = tk.Checkbutton(
            footer,
            text="Speak replies",
            variable=speak_var,
            state="normal" if self._voice.can_speak else "disabled",
        )
        speak_check.pack(side="right")
        self._speak_replies = speak_var

        root.protocol("WM_DELETE_WINDOW", self._close)
        root.after(120, self._poll_results)
        self._append("System", f"{self._settings.assistant_name} is ready. Type a request to begin.")
        entry.focus_set()
        root.mainloop()

    def _submit(self, _event: Any = None) -> None:
        if self._root is None:
            return
        query = self._entry.get().strip()
        if not query:
            return
        if self._busy:
            self._status.configure(text="Please wait for the current request")
            return
        self._busy = True
        self._entry.delete(0, "end")
        self._append("You", query)
        self._status.configure(text="Thinking...")
        threading.Thread(target=self._process, args=(query,), daemon=True).start()

    def _process(self, query: str) -> None:
        try:
            response = self._assistant.respond(query)
        except Exception:
            logger.exception("The GUI request failed unexpectedly")
            response = "The request could not be completed. Check the logs for details."
        self._results.put((query, response))

    def _poll_results(self) -> None:
        if self._root is None:
            return
        try:
            _query, response = self._results.get_nowait()
        except queue.Empty:
            pass
        else:
            self._append("Assistant", response)
            self._busy = False
            self._status.configure(text="Ready")
            if self._speak_replies.get():
                threading.Thread(target=self._voice.speak, args=(response,), daemon=True).start()

        if self._stop_event.is_set():
            self._close()
            return
        self._root.after(120, self._poll_results)

    def _append(self, speaker: str, text: str) -> None:
        if self._transcript is None:
            return
        self._transcript.configure(state="normal")
        self._transcript.insert("end", f"{speaker}: {text}\n\n")
        self._transcript.configure(state="disabled")
        self._transcript.see("end")

    def _close(self) -> None:
        if self._root is None:
            return
        self._stop_event.set()
        root = self._root
        self._root = None
        logger.info("Closing the graphical interface")
        root.destroy()


def setup_logging(level: str, log_dir: Path) -> None:
    """Configure console and rotating JSON file handlers."""
    log_dir.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    root_logger.addHandler(console)

    file_handler = RotatingFileHandler(
        log_dir / "asistente.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(JsonFormatter())
    root_logger.addHandler(file_handler)

    for noisy_logger in ("urllib3", "requests", "comtypes"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)


def install_signal_handlers(stop_event: threading.Event) -> None:
    """Stop the active session cleanly on SIGINT and SIGTERM."""

    def handle(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s, shutting down", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, handle)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle)


def next_query(settings: Settings, voice: VoiceEngine, voice_input: bool) -> str | None:
    """Return the next user query, preferring voice when it is enabled."""
    if voice_input:
        logger.info("Listening for a voice command")
        transcript = voice.listen()
        if transcript:
            print(f"You (voice): {transcript}", flush=True)
            return transcript
        logger.warning("No voice command captured, falling back to text input")
    try:
        return input(f"{settings.assistant_name} > ").strip()
    except (EOFError, KeyboardInterrupt):
        return None


def run_cli(
    assistant: Assistant,
    settings: Settings,
    voice: VoiceEngine,
    stop_event: threading.Event,
    *,
    voice_input: bool,
    speak_responses: bool,
) -> None:
    """Run the interactive text or voice loop until an exit condition occurs."""
    logger.info(
        "%s ready in %s mode. Type 'exit' to quit.",
        settings.assistant_name,
        "voice" if voice_input else "text",
    )
    while not stop_event.is_set():
        query = next_query(settings, voice, voice_input)
        if query is None:
            break
        if normalize_text(query) in _EXIT_COMMANDS:
            logger.info("Exit command received")
            break
        if not query:
            continue
        response = assistant.respond(query)
        print(f"\n{settings.assistant_name}: {response}\n", flush=True)
        if speak_responses:
            voice.speak(response)
    logger.info("CLI session finished")


def build_parser() -> argparse.ArgumentParser:
    """Create the command line parser for the entry point."""
    parser = argparse.ArgumentParser(description="ASISTENTE_AI modular desktop assistant")
    parser.add_argument("--mode", choices=("cli", "voice", "gui"), default="cli")
    parser.add_argument("--once", metavar="QUERY", help="Process one query, print the answer and exit")
    parser.add_argument(
        "--log-level",
        choices=("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"),
        dest="log_level",
        help="Override the LOG_LEVEL environment setting",
    )
    parser.add_argument("--no-voice", action="store_true", help="Disable speech input and output")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Start the assistant in the requested mode."""
    args = build_parser().parse_args(argv)
    settings = get_settings()
    setup_logging(args.log_level or settings.log_level, settings.log_path)
    stop_event = threading.Event()
    install_signal_handlers(stop_event)

    plugins = PluginManager((settings.plugins_path,))
    plugins.discover()

    llm_client = LLMClient(
        base_url=settings.llm_base_url,
        api_key=settings.api_key,
        model=settings.llm_model,
        timeout=settings.llm_timeout_seconds,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
    )

    # Initialize conversation memory with graceful fallback
    conversation_store = None
    try:
        conversation_store = ConversationStore(settings.log_path / "conversations.db")
    except Exception as e:
        logger.warning(f"Conversation store (ChromaDB) failed: {e}")
        logger.info("Trying with in-memory ChromaDB...")
        try:
            # Try with in-memory ChromaDB
            import chromadb
            from chromadb.config import Settings as ChromaSettings
            chroma_client = chromadb.Client(settings=ChromaSettings(anonymized_telemetry=False))
            # Create a simple wrapper that uses in-memory chroma
            class SimpleConversationStore:
                def __init__(self, db_path):
                    self._db_path = Path(db_path)
                    self._db_path.parent.mkdir(parents=True, exist_ok=True)
                    self._init_db()
                    self._chroma = chroma_client
                    self._collection = self._chroma.get_or_create_collection(
                        name="conversation_messages", metadata={"hnsw:space": "cosine"}
                    )
                def _init_db(self):
                    import sqlite3
                    with sqlite3.connect(self._db_path) as conn:
                        conn.execute("""
                            CREATE TABLE IF NOT EXISTS conversations (
                                id TEXT PRIMARY KEY, title TEXT, created_at TEXT NOT NULL,
                                updated_at TEXT NOT NULL, metadata TEXT
                            )
                        """)
                        conn.execute("""
                            CREATE TABLE IF NOT EXISTS messages (
                                id INTEGER PRIMARY KEY AUTOINCREMENT,
                                conversation_id TEXT NOT NULL, role TEXT NOT NULL,
                                content TEXT NOT NULL, timestamp TEXT NOT NULL,
                                metadata TEXT, FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                            )
                        """)
                def _conn(self):
                    import sqlite3
                    conn = sqlite3.connect(self._db_path)
                    conn.row_factory = sqlite3.Row
                    conn.execute("PRAGMA foreign_keys = ON")
                    return conn
                def add_message(self, conv_id, role, content, metadata=None):
                    import json
                    from datetime import datetime, timezone
                    ts = datetime.now(timezone.utc).isoformat()
                    with self._conn() as conn:
                        cur = conn.execute(
                            "INSERT INTO messages(conversation_id,role,content,timestamp,metadata) VALUES(?,?,?,?,?)",
                            (conv_id, role, content, ts, json.dumps(metadata or {}))
                        )
                        msg_id = cur.lastrowid
                        # Also index in chroma
                        try:
                            self._collection.add(
                                documents=[content], metadatas=[{"conversation_id": conv_id, "role": role}],
                                ids=[f"{conv_id}_{msg_id}"]
                            )
                        except Exception:
                            pass
                        return msg_id
                def get_messages(self, conv_id, limit=50):
                    with self._conn() as conn:
                        rows = conn.execute(
                            "SELECT * FROM messages WHERE conversation_id=? ORDER BY timestamp DESC LIMIT ?",
                            (conv_id, limit)
                        ).fetchall()
                        return [dict(r) for r in rows]
                def create_conversation(self, title=""):
                    import uuid
                    from datetime import datetime, timezone
                    conv_id = str(uuid.uuid4())[:8]
                    now = datetime.now(timezone.utc).isoformat()
                    with self._conn() as conn:
                        conn.execute("INSERT INTO conversations(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                                     (conv_id, title, now, now))
                    return conv_id
                def close(self):
                    pass
            conversation_store = SimpleConversationStore(settings.log_path / "conversations.db")
            logger.info("Using simplified in-memory conversation store")
        except Exception as e2:
            logger.error(f"All conversation store attempts failed: {e2}")
            raise

    voice = VoiceEngine(
        language=settings.voice_language,
        rate=settings.voice_rate,
        listen_timeout=settings.voice_listen_timeout,
        phrase_time_limit=settings.voice_phrase_time_limit,
    )
    assistant = Assistant(settings, plugins, llm_client, conversation_store)

    want_voice = settings.voice_enabled and not args.no_voice
    speak_responses = want_voice and voice.can_speak
    voice_input = args.mode == "voice" and want_voice
    if args.mode == "voice" and not voice_input:
        logger.warning("Voice mode requested but voice support is disabled or unavailable")
    if voice_input and not voice.has_microphone():
        logger.warning("No microphone detected, continuing with text input")
        voice_input = False

    try:
        if args.once:
            response = assistant.respond(args.once)
            print(response, flush=True)
            if speak_responses:
                voice.speak(response)
            return 0

        if args.mode == "gui":
            try:
                AssistantWindow(assistant, settings, voice, stop_event).run()
            except Exception:
                logger.exception("The graphical interface could not start, falling back to the CLI")
                run_cli(
                    assistant,
                    settings,
                    voice,
                    stop_event,
                    voice_input=False,
                    speak_responses=speak_responses,
                )
            return 0

        run_cli(
            assistant,
            settings,
            voice,
            stop_event,
            voice_input=voice_input,
            speak_responses=speak_responses,
        )
        return 0
    finally:
        llm_client.close()
        conversation_store.close()
        logger.info("Shutdown complete")


if __name__ == "__main__":
    raise SystemExit(main())
