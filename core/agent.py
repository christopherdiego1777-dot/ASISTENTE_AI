"""Autonomous plan/act/observe loop that can retry until a goal is achieved."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from core.llm_client import ChatMessage, LLMError
from core.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AgentAction:
    """One decision produced by the model."""

    thought: str
    action: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AgentStep:
    """An executed action plus what the machine returned."""

    thought: str
    action: str
    args: dict[str, Any]
    observation: str
    ok: bool


@dataclass(frozen=True, slots=True)
class AgentResult:
    """Final answer and the trace of everything the agent tried."""

    answer: str
    steps: tuple[AgentStep, ...] = ()
    success: bool = False


def parse_action(raw: str) -> AgentAction | None:
    """Extract a single action object from a model response, or None."""
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    candidate = text[start : end + 1]
    try:
        data = json.loads(candidate)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    action = data.get("action") or data.get("tool")
    if not isinstance(action, str) or not action.strip():
        return None
    args = data.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None
    # Allow {"action": "finish", "answer": "..."} as a convenience.
    if "answer" in data and "answer" not in args:
        args = {**args, "answer": data["answer"]}
    thought = data.get("thought")
    return AgentAction(
        thought=thought if isinstance(thought, str) else "",
        action=action.strip(),
        args=args,
    )


class ToolAgent:
    """Drive an LLM through tool calls, feeding errors back for retries."""

    def __init__(
        self,
        llm: Any,
        registry: ToolRegistry,
        *,
        max_steps: int = 6,
        temperature: float = 0.2,
        assistant_name: str = "Asistente",
    ) -> None:
        self._llm = llm
        self._registry = registry
        self._max_steps = max(1, int(max_steps))
        self._temperature = temperature
        self._name = assistant_name

    def execute(self, action: str, args: dict[str, Any] | None = None) -> str:
        """Execute one tool call directly, without asking the model."""
        return self._registry.execute(action, args or {})

    def run(self, goal: str, *, context: str = "") -> AgentResult:
        """Attempt ``goal`` until it finishes or the step budget is exhausted."""
        cleaned = goal.strip()
        if not cleaned:
            return AgentResult("No me diste una tarea.", (), False)
        if not getattr(self._llm, "is_configured", False):
            return AgentResult(
                "El modelo de lenguaje no está configurado, así que no puedo planificar acciones.",
                (),
                False,
            )

        messages: list[ChatMessage] = [
            ChatMessage("system", self._system_prompt(context)),
            ChatMessage("user", f"Objetivo: {cleaned}"),
        ]
        steps: list[AgentStep] = []

        for _ in range(self._max_steps):
            raw = self._ask(messages)
            if raw is None:
                return AgentResult(
                    "El modelo dejó de responder mientras ejecutaba la tarea.",
                    tuple(steps),
                    False,
                )
            action = parse_action(raw)
            if action is None:
                messages.append(ChatMessage("assistant", raw))
                messages.append(
                    ChatMessage(
                        "user",
                        "Formato inválido. Responde SOLO un objeto JSON con "
                        '"thought", "action" y "args".',
                    )
                )
                continue
            if action.action == "finish":
                answer = str(action.args.get("answer", "")).strip() or "Listo."
                return AgentResult(answer, tuple(steps), True)

            ok = True
            try:
                observation = self._registry.execute(action.action, action.args)
            except Exception as exc:  # the model must see the failure and retry
                ok = False
                observation = f"ERROR: {exc}"
                logger.info("Agent tool '%s' failed: %s", action.action, exc)
            steps.append(
                AgentStep(
                    thought=action.thought,
                    action=action.action,
                    args=action.args,
                    observation=observation,
                    ok=ok,
                )
            )
            messages.append(ChatMessage("assistant", raw))
            messages.append(
                ChatMessage(
                    "user",
                    f"Observación de '{action.action}': {observation}\n"
                    "Si el objetivo no está cumplido, propone el siguiente paso. "
                    "Si ya está cumplido, usa action 'finish'.",
                )
            )
            messages = [messages[0], messages[1], *messages[-8:]]

        return AgentResult(
            self._summarize(messages, steps),
            tuple(steps),
            False,
        )

    def _ask(self, messages: list[ChatMessage]) -> str | None:
        try:
            return self._llm.chat(messages, temperature=self._temperature)
        except LLMError:
            logger.exception("Agent LLM call failed")
            return None
        except Exception:
            logger.exception("Agent LLM call failed unexpectedly")
            return None

    def _summarize(self, messages: list[ChatMessage], steps: list[AgentStep]) -> str:
        prompt = ChatMessage(
            "user",
            "Agotaste el presupuesto de pasos. Resume en una frase qué lograste y qué faltó.",
        )
        try:
            summary = self._llm.chat([*messages, prompt], temperature=0.1)
        except Exception:
            summary = ""
        if summary and summary.strip():
            return summary.strip()
        if steps:
            last = steps[-1]
            return f"Me quedé en el último paso ('{last.action}'): {last.observation[:200]}"
        return "No pude completar la tarea."

    def _system_prompt(self, context: str) -> str:
        context_block = context.strip() or "Sin contexto adicional."
        return (
            f"Eres {self._name}, un agente autónomo que controla una PC con Windows. "
            "Trabajas en pasos y puedes usar herramientas reales.\n"
            "En cada respuesta devuelve EXACTAMENTE un objeto JSON, sin texto adicional:\n"
            '{"thought": "...", "action": "<herramienta>", "args": {...}}\n'
            "Cuando el objetivo esté cumplido:\n"
            '{"thought": "...", "action": "finish", "args": {"answer": "..."}}\n'
            "Reglas:\n"
            "- Usa solo las herramientas listadas.\n"
            "- Espera la observación antes de afirmar que algo funcionó; no inventes resultados.\n"
            "- Si una herramienta falla, lee el error y prueba otra estrategia.\n"
            "- No ejecutes acciones destructivas que el usuario no haya pedido explícitamente.\n"
            "- Cuando termines, responde en una sola frase corta y natural, sin JSON ni comandos.\n"
            "- Responde en el idioma del usuario.\n\n"
            f"Contexto del equipo:\n{context_block}\n\n"
            f"Herramientas disponibles:\n{self._registry.describe()}"
        )
