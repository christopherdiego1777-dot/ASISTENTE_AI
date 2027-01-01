"""Tests for the steps that run inside loops, conditions and parallel branches."""

from __future__ import annotations

import ast
import asyncio
import threading
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from core.llm_client import LLMClient
from core.workflow import WorkflowDefinition, WorkflowExecutor, WorkflowParser, WorkflowStateStore

FIXTURES = Path(__file__).parent / "fixtures"


def set_variable(step_id: str, name: str, value: str, **extra: Any) -> dict[str, Any]:
    return {"id": step_id, "type": "set_variable", "config": {"name": name, "value": value}, **extra}


def run(steps: list[dict], variables: dict[str, Any] | None = None, llm: Any = None) -> dict:
    executor = WorkflowExecutor()
    if llm is not None:
        executor.set_llm_client(llm)
    workflow = WorkflowDefinition(
        name="nested",
        steps=steps,
        variables=[{"name": name, "default": value} for name, value in (variables or {}).items()],
    )
    return asyncio.run(executor.execute_workflow(workflow))


def test_loop_condition_and_parallel_run_to_completion(tmp_path: Path) -> None:
    store = WorkflowStateStore(tmp_path / "runs.db")
    workflow = WorkflowParser().parse_file(FIXTURES / "nested_steps.yaml")

    result = asyncio.run(WorkflowExecutor(state_store=store).execute_workflow(workflow))

    assert result["success"] is True, result["error"]
    assert result["completed_steps"] == ["collect", "decide", "fan_out"]
    variables = result["variables"]
    assert variables["seen"] == "ABC"
    assert variables["marked"] == "B"
    assert variables["left"] == "ABC-left"
    assert variables["right"] == "complete-right"
    saved = store.get_run(result["run_id"])
    assert saved["status"] == "completed"
    assert saved["variables"]["seen"] == "ABC"


def test_condition_runs_only_the_chosen_branch() -> None:
    step = {
        "id": "choose",
        "type": "conditional",
        "config": {
            "condition": "{{ variables.flag }}",
            "then": [set_variable("yes", "yes", "1")],
            "else": [set_variable("no", "no", "1")],
        },
    }

    assert "no" not in run([step], {"flag": "true"})["variables"]
    variables = run([step], {"flag": "false"})["variables"]
    assert variables["no"] is not None
    assert "yes" not in variables


@pytest.mark.parametrize(
    ("items", "expected"),
    [(["a", "b"], 2), ("{{ variables.values }}", 3), ('["x", "y"]', 2), ("{{ variables.values[:1] }}", 1)],
)
def test_loop_accepts_lists_and_expressions(items: Any, expected: int) -> None:
    result = run([{"id": "each", "type": "loop", "config": {"items": items}}], {"values": [1, 2, 3]})

    assert result["variables"]["each"]["count"] == expected


def test_loop_over_an_undefined_variable_fails() -> None:
    result = run([{"id": "each", "type": "loop", "config": {"items": "{{ variables.missing }}"}}])

    assert result["success"] is False
    assert "not defined" in result["error"]


def test_loop_respects_max_iterations() -> None:
    config = {"items": [1, 2, 3], "max_iterations": "{{ variables.limit }}"}

    result = run([{"id": "each", "type": "loop", "config": config}], {"limit": 2})

    assert result["variables"]["each"]["count"] == 2


def test_parallel_loops_do_not_share_their_iterator() -> None:
    def branch(name: str, items: list[str]) -> dict:
        wait = {"id": "pause", "type": "wait", "config": {"duration": 0.01}}
        append = set_variable("add", name, f"{{{{ variables.{name} }}}}{{{{ item }}}}", depends_on=["pause"])
        return {
            "name": name,
            "steps": [{"id": "each", "type": "loop", "config": {"items": items, "steps": [wait, append]}}],
        }

    branches = [branch("letters", ["a", "b"]), branch("digits", ["1", "2"])]
    result = run([{"id": "both", "type": "parallel", "config": {"branches": branches}}], {"letters": "", "digits": ""})

    assert result["variables"]["letters"] == "ab"
    assert result["variables"]["digits"] == "12"
    assert "item" not in result["variables"]


def test_parallel_branches_overlap() -> None:
    llm = Mock()
    barrier = threading.Barrier(2, timeout=5)
    llm.chat = lambda messages, temperature=None: str(barrier.wait() >= 0)
    ask = {"id": "ask", "type": "llm_call", "config": {"prompt": "hi"}}

    result = run([{"id": "both", "type": "parallel", "config": {"branches": [[ask], ask]}}], llm=llm)

    assert result["success"] is True, result["error"]


@pytest.mark.parametrize(
    "config",
    [
        {"type": "loop", "config": {"items": [1], "steps": ["BROKEN"]}},
        {"type": "conditional", "config": {"condition": "true", "then": ["BROKEN"]}},
        {"type": "parallel", "config": {"branches": [["BROKEN"]]}},
    ],
)
def test_failure_of_an_inner_step_fails_the_workflow(config: dict) -> None:
    broken = {"id": "broken", "type": "set_variable", "config": {}}
    text = str(config).replace("'BROKEN'", str(broken))
    step = {"id": "outer", **ast.literal_eval(text)}

    result = run([step, set_variable("after", "after", "1", depends_on=["outer"])])

    assert result["success"] is False
    assert "Missing variable name" in result["error"]
    assert result["failed_steps"] == ["outer"]
    assert "after" not in result["completed_steps"]


def test_invalid_inner_step_is_rejected_on_load() -> None:
    with pytest.raises(ValidationError):
        run([{"id": "each", "type": "loop", "config": {"items": [1], "steps": [{"id": "x", "type": "nope"}]}}])


def test_step_outputs_are_available_to_later_steps() -> None:
    result = run(
        [
            set_variable("first", "a", "hello"),
            set_variable("second", "b", "{{ steps.first.output.value }}", depends_on=["first"]),
        ]
    )

    assert result["variables"]["b"] == "hello"
    assert not [name for name in result["variables"] if name.startswith("step_output_")]


def test_step_named_like_its_variable_keeps_the_value() -> None:
    result = run([set_variable("total", "total", "5"), set_variable("x", "x", "{{ total }}", depends_on=["total"])])

    assert result["variables"]["total"] == "5"
    assert result["variables"]["x"] == "5"


class TestModelCall:
    """The step must work with the real client, only the HTTP session is replaced."""

    @pytest.fixture
    def client(self) -> LLMClient:
        client = LLMClient(
            base_url="https://llm.test/v1", api_key="key", model="default-model", max_tokens=77, temperature=0.1
        )
        response = Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "hola"}}]}
        client._session = Mock()
        client._session.post.return_value = response
        return client

    def test_uses_the_assistant_defaults(self, client: LLMClient) -> None:
        step = {
            "id": "ask",
            "type": "llm_call",
            "config": {"prompt": "Saluda a {{ variables.who }}", "output_variable": "reply"},
        }

        result = run([step], {"who": "Ana"}, llm=client)

        assert result["variables"]["reply"] == "hola"
        body = client._session.post.call_args.kwargs["json"]
        assert body["messages"] == [{"role": "user", "content": "Saluda a Ana"}]
        assert (body["model"], body["max_tokens"], body["temperature"]) == ("default-model", 77, 0.1)

    def test_step_options_apply_to_that_call_only(self, client: LLMClient) -> None:
        config = {"prompt": "hi", "model": "other", "max_tokens": 5, "temperature": 0.9}

        assert run([{"id": "ask", "type": "llm_call", "config": config}], llm=client)["success"] is True

        body = client._session.post.call_args.kwargs["json"]
        assert (body["model"], body["max_tokens"], body["temperature"]) == ("other", 5, 0.9)
        assert client._model == "default-model"
