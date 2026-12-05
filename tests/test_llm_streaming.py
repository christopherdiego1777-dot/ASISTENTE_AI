"""Unit tests for streaming chat completion with NVIDIA NIM."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from core.llm_client import (
    ChatMessage,
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponseError,
)


class _MockAsyncResponse:
    """Mock async response that works as an async context manager."""

    def __init__(self, chunks: list[str], status_code: int = 200):
        self._chunks = chunks
        self._index = 0
        self.status_code = status_code
        self._aread_data = b""

    async def __aenter__(self) -> "_MockAsyncResponse":
        return self

    async def __aexit__(self, *args: Any) -> None:
        pass

    async def aiter_lines(self) -> AsyncIterator[str]:
        for chunk in self._chunks:
            yield f"data: {chunk}"
        yield "data: [DONE]"

    async def aread(self) -> bytes:
        return self._aread_data


def _make_mock_client(chunks: list[str], status_code: int = 200) -> AsyncMock:
    """Create a mock async client that returns a proper async context manager."""
    mock_response = _MockAsyncResponse(chunks, status_code)

    # Create an async context manager manually
    class MockStreamCM:
        async def __aenter__(self_inner):
            return mock_response

        async def __aexit__(self_inner, *args):
            return None

    mock_async_client = AsyncMock()
    # stream() must return the context manager directly (not a coroutine)
    # Use a regular Mock for the stream method
    from unittest.mock import Mock
    mock_async_client.stream = Mock(return_value=MockStreamCM())
    return mock_async_client


class TestStreamingChat:
    """Tests for streaming chat completions."""

    @pytest.fixture
    def client(self) -> Iterator[LLMClient]:
        instance = LLMClient(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key="test-key",
            model="meta/llama-3.3-70b-instruct",
            max_retries=0,
        )
        yield instance
        instance.close()

    @pytest.mark.asyncio
    async def test_stream_chat_yields_chunks(self, client: LLMClient) -> None:
        chunks = [
            '{"choices":[{"delta":{"content":"Hello"}}]}',
            '{"choices":[{"delta":{"content":" world"}}]}',
            '{"choices":[{"delta":{"content":"!"}}]}',
        ]
        mock_async_client = _make_mock_client(chunks)

        with patch.object(client, "_get_async_client", return_value=mock_async_client):
            result = []
            async for chunk in client.stream_chat([ChatMessage("user", "Hi")]):
                result.append(chunk)

        assert result == ["Hello", " world", "!"]
        mock_async_client.stream.assert_called_once()
        call_args = mock_async_client.stream.call_args
        assert call_args[0][0] == "POST"
        assert call_args[1]["json"]["stream"] is True
        assert call_args[1]["json"]["messages"][0]["role"] == "user"

    @pytest.mark.asyncio
    async def test_stream_chat_handles_done_marker(self, client: LLMClient) -> None:
        chunks = [
            '{"choices":[{"delta":{"content":"Test"}}]}',
            '{"choices":[{"delta":{},"finish_reason":"stop"}]}',
        ]
        mock_async_client = _make_mock_client(chunks)

        with patch.object(client, "_get_async_client", return_value=mock_async_client):
            result = []
            async for chunk in client.stream_chat([ChatMessage("user", "Hi")]):
                result.append(chunk)

        assert result == ["Test"]

    @pytest.mark.asyncio
    async def test_stream_chat_raises_on_http_error(self, client: LLMClient) -> None:
        # Create a custom mock for error case
        mock_response = _MockAsyncResponse([], status_code=401)
        mock_response._aread_data = b"Unauthorized"

        class MockStreamCM:
            async def __aenter__(self_inner):
                return mock_response
            async def __aexit__(self_inner, *args):
                return None

        from unittest.mock import Mock
        mock_async_client = AsyncMock()
        mock_async_client.stream = Mock(return_value=MockStreamCM())

        with patch.object(client, "_get_async_client", return_value=mock_async_client):
            with pytest.raises(LLMRequestError, match="401"):
                async for _ in client.stream_chat([ChatMessage("user", "Hi")]):
                    pass

    @pytest.mark.asyncio
    async def test_stream_chat_handles_malformed_json(self, client: LLMClient) -> None:
        chunks = [
            '{"choices":[{"delta":{"content":"OK"}}]}',
            "not valid json",
            '{"choices":[{"delta":{"content":"after"}}]}',
        ]
        mock_async_client = _make_mock_client(chunks)

        with patch.object(client, "_get_async_client", return_value=mock_async_client):
            result = []
            async for chunk in client.stream_chat([ChatMessage("user", "Hi")]):
                result.append(chunk)

        assert result == ["OK", "after"]

    @pytest.mark.asyncio
    async def test_stream_complete_wraps_prompt(self, client: LLMClient) -> None:
        chunks = ['{"choices":[{"delta":{"content":"Streaming response"}}]}']
        mock_async_client = _make_mock_client(chunks)

        with patch.object(client, "_get_async_client", return_value=mock_async_client):
            result = []
            async for chunk in client.stream_complete("Test prompt", system_prompt="System"):
                result.append(chunk)

        assert result == ["Streaming response"]
        mock_async_client.stream.assert_called_once()
        call_args = mock_async_client.stream.call_args
        assert call_args[1]["json"]["messages"][0]["role"] == "system"
        assert call_args[1]["json"]["messages"][0]["content"] == "System"
        assert call_args[1]["json"]["messages"][1]["role"] == "user"
        assert call_args[1]["json"]["messages"][1]["content"] == "Test prompt"
        assert call_args[1]["json"]["stream"] is True


class TestSyncStreamingWrapper:
    """Tests for synchronous wrapper around async streaming."""

    @pytest.fixture
    def client(self) -> Iterator[LLMClient]:
        instance = LLMClient(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key="test-key",
            model="meta/llama-3.3-70b-instruct",
            max_retries=0,
        )
        yield instance
        instance.close()

    def test_stream_complete_sync_collects_chunks(self, client: LLMClient) -> None:
        """Sync wrapper should collect all chunks into a string."""
        async def mock_stream_complete(*args, **kwargs):
            yield "Chunk 1"
            yield "Chunk 2"
            yield "Chunk 3"

        with patch.object(client, "stream_complete", mock_stream_complete):
            result = client.stream_complete_sync("Test prompt")

        assert result == "Chunk 1Chunk 2Chunk 3"

    def test_stream_complete_sync_with_system_prompt(self, client: LLMClient) -> None:
        """Sync wrapper should pass system_prompt through."""
        captured = {}

        async def mock_stream_complete(prompt, *, system_prompt=None, history=None, temperature=None):
            captured["prompt"] = prompt
            captured["system_prompt"] = system_prompt
            captured["history"] = history
            captured["temperature"] = temperature
            yield "Response"

        with patch.object(client, "stream_complete", mock_stream_complete):
            result = client.stream_complete_sync(
                "Test prompt",
                system_prompt="System",
                history=[ChatMessage("user", "previous")],
                temperature=0.5,
            )

        assert result == "Response"
        assert captured["prompt"] == "Test prompt"
        assert captured["system_prompt"] == "System"
        assert len(captured["history"]) == 1
        assert captured["temperature"] == 0.5


class TestBackwardCompatibility:
    """Ensure existing blocking methods still work."""

    @pytest.fixture
    def client(self) -> Iterator[LLMClient]:
        instance = LLMClient(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key="test-key",
            model="meta/llama-3.3-70b-instruct",
            max_retries=0,
        )
        yield instance
        instance.close()

    def test_chat_still_works(self, client: LLMClient) -> None:
        """Original blocking chat method should still work."""
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"choices": [{"message": {"content": "Hello"}}]}

        with patch.object(client._session, "post", return_value=response):
            result = client.chat([ChatMessage("user", "Hi")])

        assert result == "Hello"

    def test_complete_still_works(self, client: LLMClient) -> None:
        """Original blocking complete method should still work."""
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"choices": [{"message": {"content": "Hello"}}]}

        with patch.object(client._session, "post", return_value=response):
            result = client.complete("Hi", system_prompt="System")

        assert result == "Hello"