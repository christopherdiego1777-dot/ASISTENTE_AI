# ASISTENTE_AI

**An open-source, modular desktop AI assistant that connects local system capabilities with cloud or local language models.**

[![CI](https://github.com/christopherdiego1777-dot/ASISTENTE_AI/actions/workflows/ci.yml/badge.svg)](https://github.com/christopherdiego1777-dot/ASISTENTE_AI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Status: v0.1.0-alpha](https://img.shields.io/badge/Status-v0.1.0--alpha-orange.svg)]()

ASISTENTE_AI is a Python desktop assistant built around a small core and a dynamic plugin system. It routes natural-language requests to local plugins first, so tasks such as reading system metrics or opening an application do not depend on a remote model. Anything that remains unresolved can be sent to an OpenAI-compatible endpoint or NVIDIA NIM.

The current `v0.1.0-alpha` release is a functional MVP: the plugin lifecycle, configuration layer, HTTP client, voice fallback, CLI, Tkinter GUI, tests and CI pipeline are in place and usable.

## Table of Contents

- [Current Capabilities](#current-capabilities)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Writing a Plugin](#writing-a-plugin)
- [Project Structure](#project-structure)
- [Testing and Quality](#testing-and-quality)
- [Security Notes](#security-notes)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

## Current Capabilities

- Dynamic plugin discovery from the `plugins/` directory using `importlib`.
- Deterministic routing based on trigger word boundaries, match score and plugin priority.
- Isolated plugin execution: a failing plugin returns an error result and does not stop the assistant.
- Typed configuration with Pydantic v2 and `pydantic-settings`.
- API keys stored as `SecretStr` and excluded from logs.
- OpenAI-compatible and NVIDIA NIM chat completions with retries, timeouts and structured exceptions.
- System monitoring through `psutil`: CPU, memory, disk and top processes by resident memory.
- Cross-platform application launcher with an executable allowlist and no shell execution.
- Optional URL opening and desktop window shortcuts through PyAutoGUI.
- Dual interaction modes: text through the CLI or Tkinter, and speech through SpeechRecognition and pyttsx3.
- Automatic fallback to text when the microphone, audio backend or recognition service is unavailable.
- Console and rotating JSON logs with configurable levels.
- Clean shutdown on `SIGINT` and `SIGTERM`.
- Pytest suite, Ruff configuration and a GitHub Actions matrix for Python 3.10, 3.11 and 3.12.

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
| Settings, .env, validation   |       | SpeechRecognition + TTS   |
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
| monitor      |  | plugin       |          | plugin -> LLM -> text |
+--------------+  +--------------+          +----------+-----------+
                                                       |
                                                       v
                                            +----------------------+
                                            |  core/llm_client.py  |
                                            | OpenAI / NVIDIA NIM  |
                                            +----------------------+
```

Request flow:

1. `main.py` collects a request from the CLI, GUI or microphone.
2. `PluginManager.resolve()` scores every registered plugin with `BasePlugin.match_score()`.
3. The highest score wins; ties are resolved by the lower `priority` value.
4. A matching plugin runs through `PluginManager.execute()` and returns a `PluginResult`.
5. If no plugin matches, `Assistant.respond()` calls `LLMClient.complete()`.
6. If the LLM is not configured or fails, a deterministic text fallback is returned.

## Requirements

- Python 3.10, 3.11 or 3.12.
- `pip` and a virtual environment.
- Tkinter for GUI mode. It ships with the official Windows and macOS installers; on Debian-based Linux install `python3-tk`.
- PortAudio and development headers for microphone input. On Debian-based Linux install `portaudio19-dev` and `libasound2-dev`.
- `espeak` or `espeak-ng` on Linux for pyttsx3 speech synthesis.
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
LLM_MODEL=meta/llama-3.3-70b-instruct
```

The `.env` file is ignored by Git. Only `.env.example` is versioned.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_PROVIDER` | `nvidia_nim` | Informational provider label. |
| `LLM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | API root or a full `/chat/completions` URL. |
| `LLM_API_KEY` | empty | Bearer token. The client is disabled while empty. |
| `LLM_MODEL` | `meta/llama-3.3-70b-instruct` | Model identifier sent to the provider. |
| `LLM_TIMEOUT_SECONDS` | `30` | Read timeout for one completion request. |
| `LLM_MAX_TOKENS` | `512` | Maximum completion tokens. |
| `LLM_TEMPERATURE` | `0.3` | Sampling temperature between 0 and 2. |
| `LOG_LEVEL` | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO` or `DEBUG`. |
| `LOG_DIR` | `logs` | Directory for the rotating JSON log. |
| `VOICE_ENABLED` | `false` | Enables speech input and output. |
| `VOICE_LANGUAGE` | `es-ES` | Recognition language and preferred voice locale. |
| `VOICE_RATE` | `175` | Text-to-speech rate in words per minute. |
| `VOICE_LISTEN_TIMEOUT` | `6` | Seconds to wait for speech to begin. |
| `VOICE_PHRASE_TIME_LIMIT` | `12` | Maximum seconds captured for one phrase. |
| `ASSISTANT_NAME` | `Asistente` | Name displayed in the CLI, GUI and prompts. |
| `PLUGINS_DIR` | `plugins` | Directory scanned for plugin modules. |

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

Tkinter GUI:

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

Example session:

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
|   |-- config.py
|   |-- llm_client.py
|   |-- plugin_manager.py
|   `-- voice_engine.py
|-- plugins/
|   |-- __init__.py
|   |-- app_launcher.py
|   |-- base_plugin.py
|   `-- system_monitor.py
|-- tests/
|   |-- __init__.py
|   |-- test_config.py
|   |-- test_llm_client.py
|   `-- test_plugin_manager.py
|-- .env.example
|-- .gitignore
|-- LICENSE
|-- main.py
|-- pyproject.toml
|-- README.md
`-- requirements.txt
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

The suite covers:

- Default and environment-backed `Settings` values.
- `SecretStr` behavior for `LLM_API_KEY`.
- URL normalization and rejection of invalid URLs, ranges and log levels.
- Dynamic plugin discovery from the built-in and custom directories.
- Priority-based routing, trigger scoring and false-positive prevention.
- Exception isolation and duplicate-name rejection.
- Base URL normalization for `/chat/completions`.
- Authorization headers, request payloads and string or multimodal responses.
- HTTP, timeout, connection, JSON and missing-content error paths.

The GitHub Actions workflow runs on every push and pull request to `main`. It installs the audio system libraries, installs project dependencies, runs `compileall`, executes Ruff and runs the test suite with coverage on Python 3.10, 3.11 and 3.12.

## Security Notes

- API keys are read from the environment or `.env` and are never committed.
- `SecretStr` masks the key in representations; the client only places it in the `Authorization` header.
- The LLM client verifies the configured base URL and uses TLS for HTTPS endpoints.
- The application launcher never uses `shell=True`, blocks shell metacharacters and only starts allowlisted executables.
- URLs are restricted to `http` and `https`.
- Window shortcuts act on the currently active desktop and should be used intentionally.
- No telemetry or analytics are sent by the assistant itself. Requests go only to the configured LLM endpoint and, when speech recognition is used, to the recognition service.

## Roadmap

- [x] Modular plugin contract and dynamic discovery.
- [x] Typed environment configuration and secret handling.
- [x] OpenAI-compatible and NVIDIA NIM LLM client.
- [x] CLI, Tkinter GUI, voice input and speech output.
- [x] System monitoring and allowlisted application launcher.
- [x] Automated tests, Ruff configuration and multi-version CI.
- [x] `v0.1.0-alpha` MVP release.
- [ ] Conversation memory and streaming responses.
- [ ] Hot plugin reload and installable third-party plugin packages.
- [ ] Additional automation plugins for files, windows and scheduled tasks.
- [ ] Packaging, signed installers and update checks.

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
