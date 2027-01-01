#!/usr/bin/env python3
"""ASISTENTE_AI entry point for CLI, voice and desktop GUI sessions."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import re
import signal
import sys
import threading
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.agent import ToolAgent, parse_action
from core.awareness import ActivityTracker, AwarenessStore, build_briefing, collect_snapshot
from core.config import PROJECT_ROOT, Settings, get_settings
from core.llm_client import LLMClient, LLMError
from core.memory import ContextManager, ConversationStore
from core.plugin_manager import PluginManager
from core.replies import describe_action, describe_action_failure, finalize_reply, is_pure_action_json
from core.tools import ComputerController
from core.tools.defaults import build_default_registry
from core.voice_engine import VoiceEngine
from core.workflow import WorkflowService
from plugins.base_plugin import normalize_text
from ui.desktop.window import AssistantWindow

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
    """Coordinate plugins, awareness, autonomous tools and the LLM for one session."""

    _AGENT_INTENT = re.compile(
        r"(?<!\w)(?:"
        r"mueve(?:me)?|arrastra|haz (?:doble )?clic|click|escribe|teclea|presiona|"
        r"controla|busca (?:el |la |un |una )?archivo|encuentra (?:el |la )?archivo|"
        r"organiza|instala|descarga|abre (?:el|la) (?:archivo|carpeta)|"
        r"captura de pantalla|screenshot|recuerdame|recuerda que|"
        r"genera (?:un )?plugin|crea (?:un )?plugin|automatiza|"
        r"haz que|necesito que"
        r")(?!\w)",
        re.IGNORECASE,
    )
    _AGENT_LAUNCH = re.compile(
        r"^\s*(?:abre(?:me)?|abrir|lanza(?:r)?|inicia(?:r)?|ejecuta(?:r)?|open|launch|run|start)\b",
        re.IGNORECASE,
    )

    _RUN_WORKFLOW = re.compile(
        r"^(?:ejecuta|corre|lanza|inicia|run|start)\s+(?:(?:el|the)\s+)?(?:flujo|workflow)\s+(?P<name>.+)$"
    )
    _LIST_WORKFLOWS = re.compile(
        r"^(?:lista|listar|muestra|muestrame|list|show)\s+(?:(?:los|mis|the|my)\s+)?(?:flujos|workflows)$"
    )

    def __init__(
        self,
        settings: Settings,
        plugins: PluginManager,
        llm: LLMClient,
        conversation_store: ConversationStore,
        conversation_id: str | None = None,
        *,
        agent: ToolAgent | None = None,
        awareness: AwarenessStore | None = None,
        tracker: ActivityTracker | None = None,
        workflows: WorkflowService | None = None,
        workflow_wait_seconds: float | None = 30.0,
    ) -> None:
        self._settings = settings
        self._plugins = plugins
        self._llm = llm
        self._conversation_store = conversation_store
        self._conversation_id = conversation_id or str(uuid.uuid4())[:8]
        self._agent = agent
        self._awareness = awareness
        self._tracker = tracker
        self._workflows = workflows
        self._workflow_wait_seconds = workflow_wait_seconds
        self._warmed_up = False
        self._briefing = ""
        self._session_started = False
        self._context_manager = ContextManager(
            conversation_store,
            max_tokens=settings.llm_max_tokens * 4,  # rough token budget
            reserve_tokens=1000,
            system_prompt=(
                f"You are {settings.assistant_name}, a warm, proactive desktop assistant running locally. "
                "Answer in the user's language and speak like a trusted human aide. "
                "Be very brief: one or two short sentences, under 240 characters. "
                "Never print tool calls, JSON, commands, code blocks or raw logs unless the user explicitly asks. "
                "You can act on the computer through tools handled by the system. Never claim that an action "
                "succeeded unless an observation confirms it; if you cannot do something, explain the next attempt."
            ),
        )
        self._system_prompt = self._context_manager._system_prompt

    @property
    def conversation_id(self) -> str:
        return self._conversation_id

    def respond(self, query: str) -> str:
        """Resolve a request using plugins, the autonomous agent, then the LLM."""
        cleaned = query.strip()
        if not cleaned:
            return "Dime qué necesitas."

        # Checked first because the launcher plugin also claims "ejecuta ...".
        workflow_answer = self._respond_with_workflow(cleaned)
        if workflow_answer is not None:
            self._remember_turn(cleaned, workflow_answer)
            return workflow_answer

        plugin_result = self._plugins.execute(cleaned)
        if plugin_result is not None:
            message = plugin_result.message.strip() or ("Listo." if plugin_result.success else "No pude hacerlo.")
            self._remember_turn(cleaned, message)
            return message

        if self._agent is not None and self._should_use_agent(cleaned):
            return self._respond_with_agent(cleaned)

        if not self._llm.is_configured:
            logger.warning("No plugin matched the query and the LLM client is not configured")
            answer = "No tengo un plugin local para eso y falta configurar LLM_API_KEY."
            self._remember_turn(cleaned, answer)
            return answer

        try:
            messages = self._context_manager.build_context(self._conversation_id, cleaned)
            response = self._llm.stream_complete_sync(
                cleaned,
                system_prompt=self._system_prompt_for_request(),
                history=[
                    type("ChatMessage", (), {"role": m["role"], "content": m["content"]})()
                    for m in messages[1:-1]  # exclude system and current query
                ],
            )
            answer = self._finalize_model_reply(response)
            self._remember_turn(cleaned, answer)
            return answer
        except LLMError as exc:
            logger.error("LLM completion failed: %s", exc)
            return "El modelo no está disponible ahora mismo."

    # --------------------------------------------------------------- workflows
    def _respond_with_workflow(self, query: str) -> str | None:
        """Handle requests to list or run workflows, or return None."""
        if self._workflows is None:
            return None
        normalized = normalize_text(query).rstrip(" .!?")
        names = self._workflows.names
        if self._LIST_WORKFLOWS.match(normalized):
            return "Flujos disponibles: " + ", ".join(names) + "." if names else "No hay flujos cargados."
        request = self._RUN_WORKFLOW.match(normalized)
        if request is None:
            return None

        wanted = request["name"].strip("\"'").replace("_", " ")
        name = next((item for item in names if normalize_text(item).replace("_", " ") == wanted), None)
        if name is None:
            return f"No encontré el flujo '{request['name']}'."
        result = self._workflows.run(name, timeout=self._workflow_wait_seconds)
        if result is None:
            return f"El flujo '{name}' sigue en marcha."
        if result["success"]:
            return f"El flujo '{name}' terminó bien."
        logger.error("Workflow '%s' failed: %s", name, result.get("error"))
        return f"El flujo '{name}' falló: {result.get('error')}"

    # --------------------------------------------------------------- awareness
    def warm_up(self) -> str:
        """Scan the machine once and return the greeting for this session."""
        if self._warmed_up:
            return self._briefing
        self._warmed_up = True
        if self._awareness is not None:
            try:
                snapshot = collect_snapshot(
                    recent_days=self._settings.awareness_recent_days,
                    max_recent_files=self._settings.awareness_max_recent_files,
                )
                self._awareness.record_snapshot(snapshot)
            except Exception:
                logger.exception("The initial PC analysis failed")
            try:
                self._awareness.begin_session(self._conversation_id)
                self._session_started = True
            except Exception:
                logger.exception("Could not register the session start")
        self._briefing = self.startup_briefing()
        return self._briefing

    def shutdown(self) -> None:
        """Close the session cleanly and persist a short summary."""
        if self._awareness is None or not self._session_started:
            return
        try:
            tasks = self._awareness.recent_tasks(1)
            summary = str(tasks[-1].get("query", "")).strip() if tasks else ""
            self._awareness.end_session(self._conversation_id, summary)
        except Exception:
            logger.exception("Could not register the session end")
        finally:
            self._session_started = False

    def startup_briefing(self) -> str:
        """Return the greeting shown when a session starts."""
        if self._awareness is None:
            return f"{self._settings.assistant_name} listo."
        briefing = build_briefing(
            assistant_name=self._settings.assistant_name,
            first_run=self._awareness.is_first_run,
            changes=self._awareness.changes(),
            latest=self._awareness.latest,
            last_session=self._awareness.last_session(),
            recent_tasks=self._awareness.recent_tasks(3),
            activity_summary=self._tracker.summary() if self._tracker is not None else "",
        )
        return briefing.as_text(max_changes=1, max_suggestions=1, max_reminders=1)

    def _awareness_context(self) -> str:
        parts: list[str] = []
        if self._awareness is not None:
            parts.append(self._awareness.context_summary())
        if self._tracker is not None:
            parts.append("Actividad reciente: " + self._tracker.summary())
        return "\n".join(part for part in parts if part)

    def _system_prompt_for_request(self) -> str:
        context = self._awareness_context()
        if not context:
            return self._system_prompt
        return (
            f"{self._system_prompt}\n\n"
            "Contexto en vivo del equipo y del usuario (úsalo para personalizar la respuesta, "
            "no lo repitas literalmente):\n"
            f"{context}"
        )

    # ------------------------------------------------------------------- agent
    def _should_use_agent(self, query: str) -> bool:
        normalized = normalize_text(query)
        if normalized.startswith("/do ") or normalized.startswith("do "):
            return True
        if self._AGENT_LAUNCH.match(normalized):
            return True
        return bool(self._AGENT_INTENT.search(normalized))

    @staticmethod
    def _strip_agent_prefix(query: str) -> str:
        return re.sub(r"^(?:/do|do)\s+", "", query.strip(), flags=re.IGNORECASE)

    def _respond_with_agent(self, query: str) -> str:
        goal = self._strip_agent_prefix(query)
        assert self._agent is not None  # guarded by the caller
        result = self._agent.run(goal, context=self._awareness_context())
        answer = finalize_reply(result.answer.strip() or "No pude completar la tarea.", max_chars=240)
        if not result.success:
            logger.warning("Agent did not report success for: %s", goal)
        self._remember_turn(query, answer)
        return answer

    def _finalize_model_reply(self, raw: str) -> str:
        """Hide raw tool-call JSON and keep conversational answers short."""
        if not is_pure_action_json(raw):
            return finalize_reply(raw)
        action = parse_action(raw)
        if action is None:
            return finalize_reply(raw)
        if action.action.casefold() in {"finish", "done"}:
            return finalize_reply(str(action.args.get("answer", "")))
        if self._agent is not None:
            try:
                self._agent.execute(action.action, action.args)
            except Exception:
                logger.info("Could not execute model action '%s'", action.action)
                return describe_action_failure(action.action, action.args)
            return describe_action(action.action, action.args)
        return describe_action(action.action, action.args)

    # ------------------------------------------------------------------ memory
    def _remember_turn(self, query: str, response: str) -> None:
        self._conversation_store.add_message(self._conversation_id, "user", query)
        self._conversation_store.add_message(self._conversation_id, "assistant", response)
        if self._awareness is not None:
            self._awareness.record_task(query, response, session_id=self._conversation_id)

    def respond_streaming(self, query: str):
        """Yield the finalized response (kept for API compatibility)."""
        yield self.respond(query)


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
    greeting = assistant.warm_up()
    if greeting:
        print(f"\n{settings.assistant_name}: {greeting}\n", flush=True)
        if speak_responses:
            voice.speak(greeting)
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
        conversation_store = ConversationStore(
            settings.log_path / "conversations.db", lazy_indexing=True
        )
        threading.Thread(target=conversation_store.warm_up, daemon=True).start()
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
                        with contextlib.suppress(Exception):
                            self._collection.add(
                                documents=[content], metadatas=[{"conversation_id": conv_id, "role": role}],
                                ids=[f"{conv_id}_{msg_id}"]
                            )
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
        engine=settings.voice_engine,
        name=settings.voice_name,
        volume=settings.voice_volume,
    )

    # Continuous awareness: remember the machine between sessions.
    awareness = None
    tracker = None
    if settings.awareness_enabled:
        try:
            awareness = AwarenessStore(settings.data_path / "awareness")
        except Exception:
            logger.exception("Awareness could not start; continuing without PC memory")
        if settings.awareness_track_activity:
            tracker = ActivityTracker(interval=settings.awareness_activity_interval)

    # Autonomous control: mouse, keyboard, apps, files and retry loop.
    agent = None
    if settings.agent_enabled:
        controller = ComputerController(screenshot_dir=settings.data_path / "screenshots")
        registry = build_default_registry(
            controller=controller,
            awareness=awareness,
            tracker=tracker,
            project_root=PROJECT_ROOT,
            enable_control=settings.computer_control_enabled,
        )
        agent = ToolAgent(
            llm_client,
            registry,
            max_steps=settings.agent_max_steps,
            assistant_name=settings.assistant_name,
        )

    # Workflows: schedules and file changes only matter while a session stays open.
    workflows = None
    if settings.workflows_enabled:
        try:
            workflows = WorkflowService(
                settings.workflows_path, settings.data_path / "workflows.db", llm_client
            )
            workflows.load()
            if not args.once:
                workflows.start()
        except Exception:
            logger.exception("Workflows could not start; continuing without them")

    assistant = Assistant(
        settings,
        plugins,
        llm_client,
        conversation_store,
        agent=agent,
        awareness=awareness,
        tracker=tracker,
        workflows=workflows,
        workflow_wait_seconds=None if args.once else 30.0,
    )
    if tracker is not None:
        tracker.start()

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
        assistant.shutdown()
        if tracker is not None:
            tracker.stop()
        if workflows is not None:
            workflows.stop()
        llm_client.close()
        conversation_store.close()
        logger.info("Shutdown complete")


if __name__ == "__main__":
    raise SystemExit(main())
