---
name: Bug report
about: Report a reproducible defect in ASISTENTE_AI
title: "[Bug]: "
labels: bug
assignees: ""
---

## Description

Provide a clear and concise description of the defect.

## Steps to Reproduce

1. Configure `...`
2. Run `...`
3. Send the query `...`
4. Observe `...`

## Expected Behavior

Describe what you expected to happen.

## Actual Behavior

Describe what happened instead, including tracebacks or error messages.

## Environment

| Field | Value |
| --- | --- |
| Operating system and version | |
| Python version | |
| Installation method | `pip install -e ".[dev]"`, `requirements.txt`, source checkout |
| ASISTENTE_AI version or commit | |
| LLM provider and model | |
| Voice enabled | `true` or `false` |
| Microphone and audio backend | |
| Plugin directory | |

## Logs

Attach the relevant console output or `logs/asistente.log`. Set `LOG_LEVEL=DEBUG` before reproducing when possible.

Remove API keys, tokens, usernames and other personal data from logs before publishing them.

## Additional Context

Add screenshots, configuration snippets or related issues that help explain the problem.
