# Contributing to ASISTENTE_AI

Thank you for considering a contribution. This document describes the development workflow, mandatory quality checks and conventions used by the project.

## Development Setup

1. Fork the repository on GitHub.
2. Clone your fork and add the upstream remote:

```bash
git clone https://github.com/<your-user>/ASISTENTE_AI.git
cd ASISTENTE_AI
git remote add upstream https://github.com/christopherdiego1777-dot/ASISTENTE_AI.git
```

3. Create and activate a virtual environment:

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Linux and macOS:

```bash
source .venv/bin/activate
```

4. Install the project in editable mode with development dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

5. Create a focused branch:

```bash
git checkout -b feat/short-description
```

## Required Checks

Every pull request must pass the following commands from the repository root:

```bash
python -m ruff check .
python -m pytest
python -m compileall .
```

Requirements:

- All tests pass. New behavior requires new or updated tests.
- Ruff reports no errors. The configured rule set is `E4`, `E7`, `E9`, `F`, `I`, `B`, `UP` and `SIM`.
- Public functions, methods and classes use strict type hints compatible with Python 3.10.
- Docstrings are concise and follow the Google style where they add value.
- Do not add comments that restate the code. Explain decisions, invariants or non-obvious constraints only.
- Do not use emojis in code, tests, documentation, logs or commit messages.
- Do not commit `.env`, API keys, tokens, credentials or generated logs.
- Keep the existing architecture: configuration in `core/config.py`, routing in `core/plugin_manager.py`, HTTP access in `core/llm_client.py` and speech handling in `core/voice_engine.py`.

## Adding a Plugin

Plugins are Python modules in `plugins/` that subclass `BasePlugin`. Each plugin must define a unique `name`, a short `description`, a tuple of `triggers` and an `execute()` implementation.

```python
from typing import ClassVar

from plugins.base_plugin import BasePlugin, PluginResult


class ClipboardPlugin(BasePlugin):
    name: ClassVar[str] = "clipboard"
    description: ClassVar[str] = "Reads and writes plain-text clipboard content."
    triggers: ClassVar[tuple[str, ...]] = ("clipboard", "portapapeles")
    priority: ClassVar[int] = 100

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "Clipboard plugin response.")
```

Guidelines:

- Triggers are matched as whole words after lowercasing and removing diacritics.
- Match scores use the longest matching trigger. Lower `priority` values win ties.
- Override `match_score()` only when trigger matching is insufficient.
- Return `PluginResult(self.name, False, message)` for expected failures and raise exceptions only for unexpected errors. The manager isolates exceptions and logs them.
- Keep plugins deterministic and testable. Mock external services, filesystem access and subprocesses in unit tests.
- Use `shell=False` and explicit allowlists for any system command execution.

Add tests under `tests/` following the existing naming convention:

```python
from plugins.clipboard import ClipboardPlugin


def test_clipboard_plugin_returns_result() -> None:
    result = ClipboardPlugin().execute("clipboard status")

    assert result.success is True
    assert result.plugin == "clipboard"
```

For discovery and routing coverage, register the plugin through `PluginManager` or scan a temporary plugin directory. See `tests/test_plugin_manager.py` for complete examples.

## Commit Messages

This project uses Conventional Commits. Use one of the following prefixes:

```text
feat: add streaming support to the LLM client
fix: prevent duplicate plugin registration
docs: document the plugin lifecycle
test: cover the application launcher allowlist
chore: update the CI matrix
```

Rules:

- Use the imperative mood in the subject line: `add`, not `added` or `adds`.
- Keep the subject under 72 characters and do not end it with a period.
- Add a scope when it clarifies the area: `feat(plugins): add clipboard plugin`.
- Describe motivation and behavior in the body when the change is not self-evident.
- Reference related issues with `Closes #123` or `Refs #123`.

## Pull Request Process

1. Rebase on the latest `main` before opening the pull request.
2. Fill in the pull request template and link the related issue.
3. Ensure the full test suite, Ruff and `compileall` pass locally.
4. Keep the change focused. Separate unrelated refactors into another pull request.
5. Update the README or docstrings when public behavior changes.
6. Wait for the CI matrix to pass on Python 3.10, 3.11 and 3.12.

Maintainers may request changes for API consistency, security, test coverage or documentation. Contributions are reviewed on technical merit and compatibility with the existing architecture.

## Reporting Issues

Use the issue templates for bug reports and feature requests. Include the operating system, Python version, installation method, relevant logs and a minimal reproduction. Remove API keys and personal data from logs before publishing them.

## License

By contributing, you agree that your contributions are licensed under the MIT License.
