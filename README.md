# ASISTENTE_AI

**An open-source, modular desktop AI assistant that connects local system capabilities with cloud or local language models.**

[![CI](https://github.com/christopherdiego1777-dot/ASISTENTE_AI/actions/workflows/ci.yml/badge.svg)](https://github.com/christopherdiego1777-dot/ASISTENTE_AI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Status: v0.2.0-alpha](https://img.shields.io/badge/Status-v0.2.0--alpha-orange.svg)]()

ASISTENTE_AI is a Python desktop assistant built around a small core and a dynamic plugin system. It routes natural-language requests to local plugins first, so tasks such as reading system metrics or opening an application do not depend on a remote model. Anything that remains unresolved can be sent to an OpenAI-compatible endpoint or NVIDIA NIM.

The current `v0.2.0-alpha` release adds **continuous PC awareness** (first-run snapshot, session diffs, live activity tracking), an **autonomous tool agent** (mouse, keyboard, apps, files, retry loop), and **natural neural voices** (Microsoft edge-tts via pygame) while keeping the plugin lifecycle, configuration layer, HTTP client, CLI, Tkinter HUD, tests and CI pipeline in place.

## Table of Contents

- [Current Capabilities](#current-capabilities)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Autonomous Agent & PC Control](#autonomous-agent--pc-control)
- [Writing a Plugin](#writing-a-plugin)
- [Project Structure](#project-structure)
- [Testing and Quality](#testing-and-quality)
- [Security Notes](#security-notes)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

## Current Capabilities

- **Dynamic plugin discovery** from the `plugins/` directory using `importlib`.
- **Deterministic routing** based on trigger word boundaries, match score and plugin priority.
- **Isolated plugin execution**: a failing plugin returns an error result and does not stop the assistant.
- **Typed configuration** with Pydantic v2 and `pydantic-settings`.
- **API keys stored as `SecretStr`** and excluded from logs.
- **OpenAI-compatible and NVIDIA NIM chat completions** with retries, timeouts and structured exceptions.
- **System monitoring** through `psutil`: CPU, memory, disk and top processes by resident memory.
- **Cross-platform application launcher** with an executable allowlist and no shell execution.
- **Optional URL opening** and desktop window shortcuts through PyAutoGUI.
- **Dual interaction modes**: text through the CLI or transparent Tkinter HUD, and speech through SpeechRecognition + edge-tts/pyttsx3.
- **Automatic fallback** to text when the microphone, audio backend or recognition service is unavailable.
- **Console and rotating JSON logs** with configurable levels.
- **Clean shutdown** on `SIGINT` and `SIGTERM`.
- **Pytest suite, Ruff configuration and a GitHub Actions matrix** for Python 3.10, 3.11 and 3.12.

### New in v0.2.0

- **PC Awareness** — On first launch the assistant scans the whole machine (hardware, installed software, recent files, top processes) and saves a baseline. Later sessions diff the new snapshot against the previous one and report: new/removed software, new files, disk space changes, OS/memory changes. A compact `context_summary()` is injected into every LLM prompt.
- **Live Activity Tracking** — A background thread samples the foreground window every 20 s (Windows `GetForegroundWindow` + `psutil`) and builds a human-readable summary of recent app usage.
- **Startup Briefing** — At session start the HUD speaks and shows: time-aware greeting, changes since last session, a contextual suggestion (e.g. open newly installed app, free disk space) and a reminder of the last task.
- **Autonomous Tool Agent** — Prefix a request with `/do ` (or use natural intent like "mueve el mouse", "escribe hola", "abre calculadora") to engage the plan → act → observe → retry loop. The agent sees the current PC context, picks from ~20 tools, executes them, reads real errors, and retries until the goal is met or the step budget (default 6) is exhausted.
- **Real PC Control** — Tools: `move_mouse`, `click`, `scroll`, `type_text`, `press_keys`, `screenshot`, `open_path`, `open_app`, `open_url`, `search_files`, `remember/recall_notes`, `system_status`, `recent_files`, `installed_software`, `pc_changes`, `current_activity`. Dangerous tools are gated by `COMPUTER_CONTROL_ENABLED=true`.
- **Supervised Self-Extension** — The agent can `generate_plugin` (name + code). The source is AST-validated (blocks `subprocess`, `eval`, `exec`, destructive FS calls, forbidden imports), written to `data/generated_plugins/` and **never auto-executed** — you review and move it to `plugins/` to activate.
- **Natural Neural Voices** — Default engine `auto` uses Microsoft edge-tts (e.g. `es-ES-AlvaroNeural`, `es-MX-JorgeNeural`) played via `pygame`; falls back to local `pyttsx3` if offline. `prepare_speech()` strips markdown, code fences, URLs and symbols so the voice sounds human.

## Architecture

```text
+------------------------------+
|            main.py           |
|  CLI / GUI / Voice / --once  |
+--------------+---------------+
               |
               v
+------------------------------+       +---------------------------+
|      core/config.py          |       |      core/voice_engine.py |
| Settings, .env, validation   |       | edge-tts + pygame / pyttsx3|
+--------------+---------------+       +-------------+-------------+
               |                                     |
               v                                     |
+------------------------------+                     |
|    core/plugin_manager.py    |                     |
| discovery, scoring, routing  |                     |
+--------------+---------------+                     |
               |                                     |
       +-------+--------+                            |
       |                |                            |
       v                v                            v
+--------------+  +--------------+          +----------------------+
| System       |  | App launcher |          |      main.Assistant   |
| monitor      |  | plugin       |          | plugin -> agent -> LLM|
+--------------+  +--------------+          +----------+-----------+
                                                        |
                     +----------------------------------+------------------+
                     |                  |               |                  |
                     v                  v               v                  v
            +-----------------+ +-----------------+ +-----------------+ +-----------------+
            | core/awareness/ | |  core/tools/    | |  core/agent.py  | | core/self_exten-|
            | snapshot, store,| | registry,       | | ToolAgent       | | sion.py         |
            | activity,brief  | | computer,       | | parse_action,   | | validate_plugin,|
            +-----------------+ | defaults        | | max_steps, retry| | write_candidate |
                               +-----------------+ +-----------------+ +-----------------+
                                                        |
                                                        v
                                             +----------------------+
                                             |  core/llm_client.py  |
                                             | OpenAI / NVIDIA NIM  |
                                             +----------------------+
```

Request flow:

1. `main.py` collects a request from the CLI, GUI or microphone.
2. **Awareness warm-up** (GUI only): `Assistant.warm_up()` scans the PC, records session, builds briefing.
3. `PluginManager.resolve()` scores every registered plugin with `BasePlugin.match_score()`.
4. The highest score wins; ties are resolved by the lower `priority` value.
5. A matching plugin runs through `PluginManager.execute()` and returns a `PluginResult`.
6. If no plugin matches and the request looks like a PC action (`/do ` prefix or intent keywords), `ToolAgent.run()` drives the autonomous loop with the current awareness context.
7. If the agent finishes or the request is conversational, `Assistant.respond()` calls `LLMClient.complete()` with injected awareness context.
8. If the LLM is not configured or fails, a deterministic text fallback is returned.
9. Response is shown in the HUD (transient, up to 4 lines) and spoken if `voice_enabled`.

## Requirements

- Python 3.10, 3.11 or 3.12.
- `pip` and a virtual environment.
- Tkinter for GUI mode. It ships with the official Windows and macOS installers; on Debian-based Linux install `python3-tk`.
- PortAudio and development headers for microphone input. On Debian-based Linux install `portaudio19-dev` and `libasound2-dev`.
- `espeak` or `espeak-ng` on Linux for pyttsx3 speech synthesis.
- **Windows** for full PC control (mouse, keyboard, window tracking, software enumeration via registry). Other platforms fall back gracefully.
- Network access for the LLM provider and for Google speech recognition. Local text mode works offline.

## Installation

```bash
git clone https://github.com/christopherdiego1777-dot/ASISTENTE_AI.git
cd ASISTENTE_AI
```

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### Linux and macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and provide an API key if remote language-model responses are required:

```dotenv
LLM_BASE_URL=https://integrate.api.nvidia.com/v1
LLM_API_KEY=your-api-key
LLM_MODEL=nvidia/nemotron-3-ultra-550b-a55b
```

The `.env` file is ignored by Git. Only `.env.example` is versioned.

### One-click launcher (Windows)

Double-click `start_asistente.bat` (in the repo root or your Downloads copy). It:
- Creates/updates a `.venv` in the folder
- Installs/updates dependencies from `requirements.txt`
- Copies `.env.example` to `.env` if missing
- Launches `python main.py --mode gui`

The batch file never closes silently; it pauses on error so you can read the message.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_PROVIDER` | `nvidia_nim` | Informational provider label. |
| `LLM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | API root or a full `/chat/completions` URL. |
| `LLM_API_KEY` | empty | Bearer token. The client is disabled while empty. |
| `LLM_MODEL` | `nvidia/nemotron-3-ultra-550b-a55b` | Model identifier sent to the provider. |
| `LLM_TIMEOUT_SECONDS` | `30` | Read timeout for one completion request. |
| `LLM_MAX_TOKENS` | `2048` | Maximum completion tokens. |
| `LLM_TEMPERATURE` | `0.7` | Sampling temperature between 0 and 2. |
| `LOG_LEVEL` | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO` or `DEBUG`. |
| `LOG_DIR` | `logs` | Directory for the rotating JSON log. |
| `VOICE_ENABLED` | `false` | Enables speech input and output. |
| `VOICE_LANGUAGE` | `es-ES` | Recognition language and preferred voice locale. |
| `VOICE_RATE` | `180` | Text-to-speech rate in words per minute. |
| `VOICE_ENGINE` | `auto` | `auto` (edge-tts+pygame → pyttsx3), `edge`, or `pyttsx3`. |
| `VOICE_NAME` | `` | Explicit neural voice id (e.g. `es-ES-AlvaroNeural`). |
| `VOICE_VOLUME` | `1.0` | Playback volume 0.0–1.0. |
| `VOICE_LISTEN_TIMEOUT` | `5` | Seconds to wait for speech to begin. |
| `VOICE_PHRASE_TIME_LIMIT` | `10` | Maximum seconds captured for one phrase. |
| `AWARENESS_ENABLED` | `true` | First-run scan, session diffs, persistent memory. |
| `AWARENESS_TRACK_ACTIVITY` | `true` | Background foreground-window sampler. |
| `AWARENESS_ACTIVITY_INTERVAL` | `20` | Seconds between activity samples. |
| `AWARENESS_RECENT_DAYS` | `7` | How far back to scan for recent files. |
| `AWARENESS_MAX_RECENT_FILES` | `40` | Max files kept in snapshot. |
| `AGENT_ENABLED` | `true` | Autonomous tool-use loop. |
| `AGENT_MAX_STEPS` | `6` | Max tool calls per request. |
| `COMPUTER_CONTROL_ENABLED` | `true` | Enable dangerous tools (mouse, keyboard, type). |
| `ASSISTANT_NAME` | `Jarvis` | Name displayed in the CLI, GUI and prompts. |
| `WORKFLOWS_ENABLED` | `true` | Load workflows and listen to their triggers. |
| `WORKFLOWS_DIR` | `workflows` | Directory scanned for `.yaml` and `.yml` workflows. |
| `PLUGINS_DIR` | `plugins` | Directory scanned for plugin modules. |
| `DATA_DIR` | `data` | Directory for awareness store, screenshots, generated plugins. |

Relative paths are resolved against the repository root.

## Usage

Process a single request and exit:

```bash
python main.py --once "cpu usage"
python main.py --once "how much ram is free"
python main.py --once "open calculator"
```

Interactive CLI:

```bash
python main.py
```

Tkinter transparent HUD (Jarvis-style: orb + writing line):

```bash
python main.py --mode gui
```

Voice mode with automatic text fallback:

```bash
python main.py --mode voice
```

Command-line options:

| Option | Description |
| --- | --- |
| `--mode {cli,voice,gui}` | Select the interaction mode. Default: `cli`. |
| `--once QUERY` | Process one query, print the answer and exit. |
| `--log-level LEVEL` | Override `LOG_LEVEL` for the current process. |
| `--no-voice` | Disable speech input and output. |

Example CLI session:

```text
Asistente > how much ram is free
Memory: 12.4 GB used of 31.8 GB (39.0%)

Asistente > open calculator
Launched calculator.
```

Requests with no matching plugin are sent to the configured LLM:

```bash
python main.py --once "summarize the difference between threads and processes"
```

When the LLM is not configured, the assistant reports that no local plugin handled the request and instructs the user to set `LLM_API_KEY`.

## Autonomous Agent & PC Control

Prefix a request with `/do ` or use natural verbs to engage the agent:

```bash
python main.py --once "/do system_status"
python main.py --once "/do move_mouse 500 300"
python main.py --once "escribe hola mundo en la ventana activa"
python main.py --once "haz clic derecho en 100 200"
python main.py --once "abre la carpeta Descargas"
python main.py --once "busca archivos *.pdf en Documentos"
python main.py --once "recuerda que mi contraseña es secreta"
python main.py --once "recuerdame qué notas tengo"
```

The agent:
- Receives the goal + current awareness context (PC spec, recent activity, last tasks, notes).
- Plans a tool call (JSON: `thought`, `action`, `args`).
- Executes the tool via `ToolRegistry` (real `ComputerController` on Windows).
- Reads the observation (success or error message).
- Retries with a new strategy if the tool failed, until `max_steps` or `finish`.
- Returns a natural-language answer summarizing what was done.

**Safety**: Dangerous tools (`move_mouse`, `click`, `type_text`, `generate_plugin`) require `COMPUTER_CONTROL_ENABLED=true`. The agent never auto-executes generated plugins — they are written to `data/generated_plugins/` for your review.

## Workflows

Place `.yaml` files in `workflows/` and restart the assistant. Schedules and file changes are active while a CLI, voice or GUI session is open. Workflows with a `manual` trigger also run on request: `ejecuta el flujo resumen de notas`. `lista los flujos` shows the loaded ones.

```yaml
version: "1.0"
name: "resumen de notas"
variables:
  - name: "topics"
    type: "array"
    default: ["ventas", "soporte"]
triggers:
  - type: "manual"
  - type: "cron"
    config: {expression: "0 9 * * 1", timezone: "America/Mexico_City"}   # Mondays at 9:00
  - type: "file_watch"
    config: {paths: ["~/Documents/notas"], events: ["created", "modified"]}
steps:
  - id: each_topic
    type: "loop"
    config:
      items: "{{ variables.topics }}"
      iterator_variable: "topic"
      steps:
        - id: ask
          type: "llm_call"
          config: {prompt: "Dame una idea sobre {{ topic }}"}
  - id: check
    type: "conditional"
    depends_on: ["each_topic"]
    config:
      condition: "{{ steps.each_topic.output.count > 1 }}"
      then:
        - {id: many, type: "set_variable", config: {name: "size", value: "varios"}}
      else:
        - {id: few, type: "set_variable", config: {name: "size", value: "uno"}}
  - id: both
    type: "parallel"
    depends_on: ["check"]
    config:
      branches:
        - name: "left"
          steps: [{id: a, type: "wait", config: {duration: 1}}]
        - name: "right"
          steps: [{id: b, type: "wait", config: {duration: 1}}]
```

- Steps without `depends_on` start together, also inside loops and branches. Declare the dependency when order matters.
- Cron triggers use UTC unless `timezone` is set. A file trigger provides `path`, `event_type` and `is_directory` as variables. Avoid writing to the folder a workflow watches, because that starts it again.
- Runs are stored in `data/workflows.db` and failures are written to the log.
- Not available yet: `mcp_tool` steps (the assistant has no MCP connection), webhooks, and the `retry`, `timeout_seconds`, `fallback` and `compensation` options.

## Writing a Plugin

A plugin is a Python module inside the configured plugin directory. It must subclass `BasePlugin`, define `name`, `description` and `triggers`, and implement `execute()`.

Create `plugins/hello_world.py`:

```python
from typing import ClassVar

from plugins.base_plugin import BasePlugin, PluginResult


class HelloWorldPlugin(BasePlugin):
    name: ClassVar[str] = "hello_world"
    description: ClassVar[str] = "Returns a greeting."
    triggers: ClassVar[tuple[str, ...]] = ("hello", "hola")
    priority: ClassVar[int] = 100

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "Hello from the plugin system.")
```

The plugin is discovered on the next start. Routing rules:

- `triggers` are matched as whole words after lowercasing and removing diacritics.
- The match score is the length of the longest matching trigger.
- Lower `priority` values win when scores are equal.
- Plugin names must be unique; duplicates are rejected and logged.
- Exceptions raised by `execute()` are caught and converted into a failed `PluginResult`.
- Files starting with `_` and `base_plugin.py` are skipped during discovery.

Plugins can override `match_score()` when simple trigger matching is not enough. `AppLauncherPlugin` does this to require an explicit launch verb and to avoid routing questions such as "what is open source" to the application launcher.

## Project Structure

```text
ASISTENTE_AI/
|-- .github/
|   `-- workflows/
|       `-- ci.yml
|-- core/
|   |-- __init__.py
|   |-- agent.py
|   |-- config.py
|   |-- llm_client.py
|   |-- plugin_manager.py
|   |-- self_extension.py
|   |-- voice_engine.py
|   |-- awareness/
|   |   |-- __init__.py
|   |   |-- activity.py
|   |   |-- briefing.py
|   |   |-- snapshot.py
|   |   `-- store.py
|   |-- memory/
|   |   |-- __init__.py
|   |   |-- context_manager.py
|   |   `-- conversation_store.py
|   `-- tools/
|       |-- __init__.py
|       |-- computer.py
|       |-- defaults.py
|       `-- registry.py
|-- plugins/
|   |-- __init__.py
|   |-- app_launcher.py
|   |-- base_plugin.py
|   `-- system_monitor.py
|-- tests/
|   |-- __init__.py
|   |-- test_agent_selfext_voice.py
|   |-- test_awareness.py
|   |-- test_config.py
|   |-- test_desktop.py
|   |-- test_llm_client.py
|   |-- test_llm_streaming.py
|   |-- test_mcp_client.py
|   |-- test_memory.py
|   |-- test_plugin_manager.py
|   |-- test_tools.py
|   |-- test_wake_word.py
|   |-- test_web_api.py
|   `-- workflow/
|       |-- __init__.py
|       |-- test_executor.py
|       |-- test_schema.py
|       |-- test_state_store.py
|       |-- test_triggers.py
|       `-- test_variables.py
|-- ui/
|   |-- desktop/
|   |   |-- __init__.py
|   |   |-- input_buffer.py
|   |   |-- orb.py
|   |   `-- window.py
|   `-- web/
|       |-- __init__.py
|       |-- dependencies.py
|       |-- main.py
|       `-- router.py
|-- .env.example
|-- .gitignore
|-- LICENSE
|-- main.py
|-- pyproject.toml
|-- README.md
|-- requirements.txt
`-- start_asistente.bat
```

## Testing and Quality

Run the complete suite:

```bash
python -m pytest
```

Run with coverage:

```bash
python -m pytest --cov=core --cov=plugins --cov-report=term-missing
```

Run the linter and byte-compile all sources:

```bash
python -m ruff check .
python -m compileall .
```

The suite covers (304 tests, 1 skipped):

- Default and environment-backed `Settings` values (including new awareness/agent/voice fields).
- `SecretStr` behavior for `LLM_API_KEY`.
- URL normalization and rejection of invalid URLs, ranges and log levels.
- Dynamic plugin discovery from the built-in and custom directories.
- Priority-based routing, trigger scoring and false-positive prevention.
- Exception isolation and duplicate-name rejection.
- Base URL normalization for `/chat/completions`.
- Authorization headers, request payloads and string or multimodal responses.
- HTTP, timeout, connection, JSON and missing-content error paths.
- **Awareness**: snapshots, diffs, atomic store, activity tracker, briefing builder, recent file scanner.
- **Tools**: registry, ComputerController (with headless DummyBackend), default tools (system, files, memory, control).
- **Agent**: `parse_action`, `ToolAgent` (success, retry on error, exhaust steps, invalid format).
- **Self-extension**: AST validation (forbidden imports/calls/attributes), `write_candidate`.
- **Voice**: `prepare_speech` markdown/URL/code stripping, language→voice mapping.
- **Desktop HUD**: `TextBuffer`, orb math (pulse/spin/color/frame_rate), response wrap/truncate.

The GitHub Actions workflow runs on every push and pull request to `main`. It installs the audio system libraries, installs project dependencies, runs `compileall`, executes Ruff and runs the test suite with coverage on Python 3.10, 3.11 and 3.12.

## Security Notes

- API keys are read from the environment or `.env` and are never committed.
- `SecretStr` masks the key in representations; the client only places it in the `Authorization` header.
- The LLM client verifies the configured base URL and uses TLS for HTTPS endpoints.
- The application launcher never uses `shell=True`, blocks shell metacharacters and only starts allowlisted executables.
- URLs are restricted to `http` and `https`.
- Window shortcuts act on the currently active desktop and should be used intentionally.
- **Computer control tools** are gated by `COMPUTER_CONTROL_ENABLED` and marked `dangerous` in the registry.
- **Self-generated plugins** are AST-validated: forbidden imports (`subprocess`, `ctypes`, `multiprocessing`), forbidden calls (`eval`, `exec`, `compile`, `__import__`), forbidden attributes (`os.system`, `shutil.rmtree`, `subprocess.*`). They are written to `data/generated_plugins/` and **never auto-executed** — you must move them to `plugins/` to activate.
- No telemetry or analytics are sent by the assistant itself. Requests go only to the configured LLM endpoint and, when speech recognition is used, to the recognition service.

## Roadmap

- [x] Modular plugin contract and dynamic discovery.
- [x] Typed environment configuration and secret handling.
- [x] OpenAI-compatible and NVIDIA NIM LLM client.
- [x] CLI, transparent Tkinter HUD, voice input and speech output.
- [x] System monitoring and allowlisted application launcher.
- [x] Automated tests, Ruff configuration and multi-version CI.
- [x] **v0.1.0-alpha** MVP release.
- [x] **v0.2.0-alpha** PC awareness, autonomous agent, neural voices, self-extension.
- [ ] Conversation memory with semantic search and streaming responses.
- [ ] Hot plugin reload and installable third-party plugin packages.
- [ ] Additional automation plugins for files, windows and scheduled tasks.
- [ ] Packaging, signed installers and update checks.
- [ ] Web dashboard for remote awareness/agent control.

## Contributing

1. Fork the repository and create a focused branch.
2. Install the development dependencies with `python -m pip install -e ".[dev]"`.
3. Add or update tests for every behavioral change.
4. Run `python -m pytest`, `python -m ruff check .` and `python -m compileall .` before opening a pull request.
5. Keep public interfaces typed and document behavior that affects plugin authors.

Bug reports and pull requests are welcome through the GitHub issue tracker.

## License

This project is open-source software licensed under the [MIT License](LICENSE).

Copyright (c) 2026 Christopher Diego Flores Huerta.