"""Minimal client for OpenAI-compatible and NVIDIA NIM chat endpoints with streaming support."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Literal

import httpx
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

Role = Literal["system", "user", "assistant"]


class LLMError(Exception):
    """Base class for every LLM client failure."""


class LLMConfigurationError(LLMError):
    """Raised when the client is missing required configuration."""


class LLMRequestError(LLMError):
    """Raised when the remote endpoint is unreachable or returns an error."""


class LLMResponseError(LLMError):
    """Raised when the remote payload is malformed or incomplete."""


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """A single message exchanged with a chat completion endpoint."""

    role: Role
    content: str


class LLMClient:
    """HTTP client for OpenAI-style and NVIDIA NIM chat completion APIs.

    Args:
        base_url: API root such as https://integrate.api.nvidia.com/v1, or a
            complete /chat/completions endpoint.
        api_key: Bearer token. An empty value leaves the client unconfigured.
        model: Model identifier sent to the provider.
        timeout: Read timeout in seconds for a single completion request.
        max_retries: Retry budget for transient connection and server failures.
        max_tokens: Maximum number of tokens requested in the completion.
        temperature: Default sampling temperature.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        max_retries: int = 2,
        max_tokens: int = 512,
        temperature: float = 0.3,
    ) -> None:
        self._endpoint = self._resolve_endpoint(base_url)
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout = timeout
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._session = self._build_session(max_retries)
        self._async_client: httpx.AsyncClient | None = None

    @property
    def is_configured(self) -> bool:
        """Whether an API key and model are available for remote calls."""
        return bool(self._api_key and self._model)

    # ==================== SYNCHRONOUS (BLOCKING) METHODS ====================

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        temperature: float | None = None,
    ) -> str:
        """Send a chat history and return the assistant text response.

        Raises:
            LLMConfigurationError: The client lacks an API key or messages.
            LLMRequestError: The endpoint timed out, failed, or returned an
                HTTP error status.
            LLMResponseError: The JSON body does not contain usable content.
        """
        if not self.is_configured:
            raise LLMConfigurationError("LLM API key and model must be configured")
        if not messages:
            raise LLMConfigurationError("At least one chat message is required")

        body = {
            "model": self._model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": self._max_tokens,
            "stream": False,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        started = time.monotonic()
        logger.debug("Posting chat completion to %s using model %s", self._endpoint, self._model)
        try:
            response = self._session.post(
                self._endpoint,
                headers=headers,
                json=body,
                timeout=(5.0, self._timeout),
            )
        except requests.Timeout as exc:
            raise LLMRequestError("The LLM request timed out") from exc
        except requests.RequestException as exc:
            raise LLMRequestError("The LLM endpoint could not be reached") from exc

        elapsed = time.monotonic() - started
        if response.status_code >= 400:
            detail = response.text.strip().replace("\n", " ")[:300]
            raise LLMRequestError(f"LLM endpoint returned HTTP {response.status_code}: {detail}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise LLMResponseError("LLM endpoint returned invalid JSON") from exc

        content = self._extract_content(payload)
        logger.info("LLM completion received in %.2fs (%d characters)", elapsed, len(content))
        return content

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] | None = None,
        temperature: float | None = None,
    ) -> str:
        """Wrap a user prompt with optional context and return the reply text."""
        cleaned = prompt.strip()
        if not cleaned:
            raise LLMConfigurationError("Prompt cannot be empty")
        messages: list[ChatMessage] = []
        if system_prompt:
            messages.append(ChatMessage("system", system_prompt))
        if history:
            messages.extend(history)
        messages.append(ChatMessage("user", cleaned))
        return self.chat(messages, temperature=temperature)

    # ==================== ASYNC STREAMING METHODS ====================

    async def _get_async_client(self) -> httpx.AsyncClient:
        """Get or create the async HTTP client."""
        if self._async_client is None:
            self._async_client = httpx.AsyncClient(
                timeout=httpx.Timeout(connect=5.0, read=self._timeout, write=10.0, pool=5.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._async_client

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """Stream chat completion tokens as they arrive.

        Yields:
            Text chunks from the assistant response.

        Raises:
            LLMConfigurationError: The client lacks an API key or messages.
            LLMRequestError: The endpoint timed out, failed, or returned an
                HTTP error status.
            LLMResponseError: The JSON body does not contain usable content.
        """
        if not self.is_configured:
            raise LLMConfigurationError("LLM API key and model must be configured")
        if not messages:
            raise LLMConfigurationError("At least one chat message is required")

        body = {
            "model": self._model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": self._max_tokens,
            "stream": True,
        }
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        client = await self._get_async_client()
        started = time.monotonic()
        logger.debug("Streaming chat completion from %s using model %s", self._endpoint, self._model)

        try:
            async with client.stream(
                "POST",
                self._endpoint,
                headers=headers,
                json=body,
            ) as response:
                if response.status_code >= 400:
                    detail = (await response.aread()).decode().strip().replace("\n", " ")[:300]
                    raise LLMRequestError(f"LLM endpoint returned HTTP {response.status_code}: {detail}")

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    data = line[6:].strip()  # Remove "data: " prefix
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        logger.debug("Skipping malformed SSE chunk: %s", data[:100])
                        continue

                    content = self._extract_stream_content(chunk)
                    if content:
                        yield content

        except httpx.TimeoutException as exc:
            raise LLMRequestError("The LLM request timed out") from exc
        except httpx.RequestError as exc:
            raise LLMRequestError("The LLM endpoint could not be reached") from exc

        elapsed = time.monotonic() - started
        logger.info("LLM streaming completed in %.2fs", elapsed)

    async def stream_complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """Wrap a user prompt with optional context and stream the reply."""
        cleaned = prompt.strip()
        if not cleaned:
            raise LLMConfigurationError("Prompt cannot be empty")
        messages: list[ChatMessage] = []
        if system_prompt:
            messages.append(ChatMessage("system", system_prompt))
        if history:
            messages.extend(history)
        messages.append(ChatMessage("user", cleaned))

        async for chunk in self.stream_chat(messages, temperature=temperature):
            yield chunk

    # ==================== SYNC STREAMING WRAPPER ====================

    def stream_complete_sync(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] | None = None,
        temperature: float | None = None,
    ) -> str:
        """Synchronous wrapper that collects all streamed chunks into a single string.

        Use this when you need a simple blocking call but want streaming internally.
        For true streaming UIs, use the async methods directly.
        """
        import asyncio

        async def collect() -> str:
            chunks = []
            async for chunk in self.stream_complete(
                prompt,
                system_prompt=system_prompt,
                history=history,
                temperature=temperature,
            ):
                chunks.append(chunk)
            return "".join(chunks)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Running in an event loop - create a task
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, collect())
                return future.result()
        else:
            return asyncio.run(collect())

    # ==================== CLEANUP ====================

    def close(self) -> None:
        """Release the underlying HTTP connection pools."""
        self._session.close()
        if self._async_client is not None:
            # Fire and forget - don't await in sync context
            import asyncio

            try:
                loop = asyncio.get_running_loop()
                if not loop.is_closed():
                    loop.create_task(self._async_client.aclose())
            except RuntimeError:
                # No running loop or loop is closed, try to close directly
                try:
                    asyncio.run(self._async_client.aclose())
                except RuntimeError:
                    pass  # Ignore if loop is closed
            self._async_client = None

    async def aclose(self) -> None:
        """Async close for use in async contexts."""
        self._session.close()
        if self._async_client is not None:
            await self._async_client.aclose()
            self._async_client = None

    def __enter__(self) -> LLMClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    # ==================== HELPERS ====================

    @staticmethod
    def _resolve_endpoint(base_url: str) -> str:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned:
            raise LLMConfigurationError("LLM base URL cannot be empty")
        if cleaned.endswith("/chat/completions"):
            return cleaned
        return f"{cleaned}/chat/completions"

    @staticmethod
    def _build_session(max_retries: int) -> requests.Session:
        retry = Retry(
            total=max_retries,
            connect=max_retries,
            read=max_retries,
            status=max_retries,
            backoff_factor=0.4,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"POST"}),
            respect_retry_after_header=True,
        )
        session = requests.Session()
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    @staticmethod
    def _extract_content(payload: Mapping[str, Any]) -> str:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMResponseError("LLM response does not contain choices")
        first = choices[0]
        message = first.get("message") if isinstance(first, Mapping) else None
        content = message.get("content") if isinstance(message, Mapping) else None
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            fragments = [
                item["text"]
                for item in content
                if isinstance(item, Mapping) and isinstance(item.get("text"), str)
            ]
            joined = "".join(fragments).strip()
            if joined:
                return joined
        raise LLMResponseError("LLM response does not contain assistant content")

    @staticmethod
    def _extract_stream_content(chunk: Mapping[str, Any]) -> str | None:
        """Extract text content from a streaming chunk."""
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        first = choices[0]
        if not isinstance(first, Mapping):
            return None
        delta = first.get("delta")
        if not isinstance(delta, Mapping):
            return None
        content = delta.get("content")
        if isinstance(content, str):
            return content
        return None