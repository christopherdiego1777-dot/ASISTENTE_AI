"""Unit tests for the OpenAI-compatible chat completion client."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import Mock, patch

import pytest
import requests

from core.llm_client import (
    KNOWN_MODELS,
    ChatMessage,
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponseError,
)


@pytest.fixture
def client() -> Iterator[LLMClient]:
    instance = LLMClient(
        base_url="https://api.example.com/v1",
        api_key="test-key",
        model="test-model",
        max_retries=0,
        enable_fallback=False,  # Disable fallback for unit tests
    )
    yield instance
    instance.close()


def build_response(payload: Any, status_code: int = 200, text: str = "") -> Mock:
    response = Mock(spec=requests.Response)
    response.status_code = status_code
    response.text = text
    response.json.return_value = payload
    return response


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.example.com/v1", "https://api.example.com/v1/chat/completions"),
        ("https://api.example.com/v1/", "https://api.example.com/v1/chat/completions"),
        (
            "https://api.example.com/v1/chat/completions",
            "https://api.example.com/v1/chat/completions",
        ),
        (
            "https://integrate.api.nvidia.com/v1/",
            "https://integrate.api.nvidia.com/v1/chat/completions",
        ),
    ],
)
def test_endpoint_is_normalized(base_url: str, expected: str) -> None:
    instance = LLMClient(base_url=base_url, api_key="key", model="model", max_retries=0)
    try:
        assert instance._endpoint == expected
    finally:
        instance.close()


def test_chat_sends_bearer_token_and_payload(client: LLMClient) -> None:
    response = build_response({"choices": [{"message": {"content": "Hello"}}]})

    with patch.object(client._session, "post", return_value=response) as post:
        answer = client.complete("Hi", system_prompt="You are helpful.")

    assert answer == "Hello"
    _, kwargs = post.call_args
    assert kwargs["headers"]["Authorization"] == "Bearer test-key"
    assert kwargs["headers"]["Content-Type"] == "application/json"
    assert kwargs["json"]["model"] == "test-model"
    assert kwargs["json"]["messages"] == [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "Hi"},
    ]
    assert kwargs["json"]["stream"] is False
    assert kwargs["timeout"] == (5.0, 30.0)


def test_string_content_is_returned(client: LLMClient) -> None:
    response = build_response({"choices": [{"message": {"content": "  trimmed answer  "}}]})

    with patch.object(client._session, "post", return_value=response):
        answer = client.chat([ChatMessage("user", "question")])

    assert answer == "trimmed answer"


def test_multimodal_content_is_joined(client: LLMClient) -> None:
    response = build_response(
        {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "text", "text": "Hello "},
                            {"type": "text", "text": "world"},
                        ]
                    }
                }
            ]
        }
    )

    with patch.object(client._session, "post", return_value=response):
        answer = client.chat([ChatMessage("user", "question")])

    assert answer == "Hello world"


def test_unconfigured_client_raises_configuration_error() -> None:
    instance = LLMClient(base_url="https://api.example.com/v1", api_key="", model="model", max_retries=0)
    try:
        with pytest.raises(LLMConfigurationError):
            instance.chat([ChatMessage("user", "question")])
    finally:
        instance.close()


def test_empty_message_list_raises_configuration_error(client: LLMClient) -> None:
    with pytest.raises(LLMConfigurationError, match="At least one"):
        client.chat([])


@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (401, "invalid api key"),
        (404, "model not found"),
        (500, "internal server error"),
    ],
)
def test_http_errors_raise_request_error(client: LLMClient, status_code: int, body: str) -> None:
    response = build_response({}, status_code=status_code, text=body)

    with patch.object(client._session, "post", return_value=response), pytest.raises(
        LLMRequestError, match=str(status_code)
    ):
        client.chat([ChatMessage("user", "question")])


def test_timeout_raises_request_error(client: LLMClient) -> None:
    with patch.object(
        client._session, "post", side_effect=requests.Timeout("slow")
    ), pytest.raises(LLMRequestError, match="timed out"):
        client.chat([ChatMessage("user", "question")])


def test_connection_failure_raises_request_error(client: LLMClient) -> None:
    with patch.object(
        client._session, "post", side_effect=requests.ConnectionError("down")
    ), pytest.raises(LLMRequestError, match="could not be reached"):
        client.chat([ChatMessage("user", "question")])


def test_invalid_json_raises_response_error(client: LLMClient) -> None:
    response = build_response({})
    response.json.side_effect = ValueError("invalid json")

    with patch.object(client._session, "post", return_value=response), pytest.raises(
        LLMResponseError, match="invalid JSON"
    ):
        client.chat([ChatMessage("user", "question")])


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {}}]},
        {"choices": [{"message": {"content": []}}]},
    ],
)
def test_payload_without_content_raises_response_error(client: LLMClient, payload: dict[str, Any]) -> None:
    response = build_response(payload)

    with patch.object(client._session, "post", return_value=response), pytest.raises(LLMResponseError):
        client.chat([ChatMessage("user", "question")])


def test_reasoning_content_is_used_when_content_is_empty(client: LLMClient) -> None:
    """Reasoning models return content=null and text in reasoning_content."""
    response = build_response(
        {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "reasoning_content": "  the actual answer  ",
                    }
                }
            ]
        }
    )

    with patch.object(client._session, "post", return_value=response):
        answer = client.chat([ChatMessage("user", "question")])

    assert answer == "the actual answer"


def test_known_models_use_the_real_550b_api_id() -> None:
    """The API exposes nvidia/nemotron-3-ultra-550b-a55b, not the short alias."""
    assert KNOWN_MODELS[0] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert "nvidia/nemotron-3-ultra" not in KNOWN_MODELS
    # Dead model ids that returned HTTP 410/404 must not be used as fallbacks.
    assert "meta/llama-3.1-70b-instruct" not in KNOWN_MODELS
