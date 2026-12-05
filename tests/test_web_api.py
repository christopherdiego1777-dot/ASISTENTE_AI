"""Unit tests for Web API (FastAPI + WebSocket)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi.testclient import TestClient

from ui.web.test_app import test_app, set_test_assistant, set_test_store
from core.memory import ConversationStore
from main import Assistant


class TestWebAPI:
    """Tests for FastAPI REST endpoints."""

    @pytest.fixture
    def mock_assistant(self):
        """Create a mock assistant."""
        assistant = Mock(spec=Assistant)
        assistant.conversation_id = "test-conv-123"
        assistant.respond = Mock(return_value="Test response")
        assistant._llm = Mock()
        assistant._llm.stream_complete_sync = Mock(return_value=iter(["Test ", "response"]))
        assistant._system_prompt = "System prompt"
        assistant._context_manager = Mock()
        assistant._context_manager.build_context = Mock(return_value=[
            {"role": "system", "content": "System prompt"},
            {"role": "user", "content": "Hello"},
        ])
        assistant._conversation_store = Mock(spec=ConversationStore)
        return assistant

    @pytest.fixture
    def mock_store(self):
        """Create a mock conversation store."""
        return Mock(spec=ConversationStore)

    @pytest.fixture
    def client(self, mock_assistant, mock_store):
        """Create test client with mocked dependencies."""
        set_test_assistant(mock_assistant)
        set_test_store(mock_store)
        return TestClient(test_app)

    def teardown_method(self):
        """Clear test globals after each test."""
        set_test_assistant(None)
        set_test_store(None)

    def test_health_endpoint(self, client):
        """Health check endpoint returns OK."""
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_chat_endpoint(self, client, mock_assistant):
        """POST /chat returns assistant response."""
        response = client.post("/chat", json={"message": "Hello"})
        assert response.status_code == 200
        data = response.json()
        assert data["response"] == "Test response"
        assert data["conversation_id"] == "test-conv-123"
        mock_assistant.respond.assert_called_once_with("Hello")

    def test_chat_endpoint_empty_message(self, client):
        """Empty message returns 400."""
        response = client.post("/chat", json={"message": ""})
        assert response.status_code == 422  # Pydantic validation error

    def test_conversations_list(self, client, mock_store):
        """GET /conversations returns list."""
        mock_store.list_conversations.return_value = [
            {"id": "conv-1", "title": "Chat 1", "created_at": "2024-01-01T00:00:00Z", "updated_at": "2024-01-01T00:00:00Z"},
        ]
        response = client.get("/conversations")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["id"] == "conv-1"

    def test_conversation_messages(self, client, mock_store):
        """GET /conversations/{id}/messages returns messages."""
        mock_store.get_messages.return_value = [
            {"role": "user", "content": "Hello", "timestamp": "2024-01-01T00:00:00Z", "metadata": None},
            {"role": "assistant", "content": "Hi!", "timestamp": "2024-01-01T00:00:01Z", "metadata": None},
        ]
        response = client.get("/conversations/conv-1/messages")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2


class TestWebSocketStreaming:
    """Tests for WebSocket streaming endpoint."""

    @pytest.fixture
    def mock_assistant(self):
        """Create a mock assistant with streaming."""
        assistant = Mock(spec=Assistant)
        assistant.conversation_id = "test-conv-123"
        assistant._llm = Mock()
        assistant._llm.stream_complete_sync = Mock(return_value=iter(["Chunk 1", "Chunk 2", "Chunk 3"]))
        assistant._system_prompt = "System"
        assistant._context_manager = Mock()
        assistant._context_manager.build_context = Mock(return_value=[
            {"role": "system", "content": "System"},
            {"role": "user", "content": "Hello"},
        ])
        assistant._conversation_store = Mock(spec=ConversationStore)
        return assistant

    @pytest.fixture
    def client(self, mock_assistant):
        """Create test client with mocked assistant."""
        set_test_assistant(mock_assistant)
        set_test_store(Mock(spec=ConversationStore))
        return TestClient(test_app)

    def teardown_method(self):
        """Clear test globals after each test."""
        set_test_assistant(None)
        set_test_store(None)

    def test_websocket_connect(self, client, mock_assistant):
        """WebSocket connects and streams response."""
        with client.websocket_connect("/ws/chat") as ws:
            ws.send_json({"message": "Hello", "conversation_id": "test-conv-123"})

            chunks = []
            while True:
                try:
                    data = ws.receive_json()
                    if data["type"] == "chunk":
                        chunks.append(data["content"])
                    elif data["type"] == "done":
                        break
                except Exception:
                    break

            assert chunks == ["Chunk 1", "Chunk 2", "Chunk 3"]

    def test_websocket_invalid_message(self, client, mock_assistant):
        """WebSocket rejects invalid messages."""
        with client.websocket_connect("/ws/chat") as ws:
            ws.send_json({"invalid": "data"})
            data = ws.receive_json()
            assert data["type"] == "error"


class TestWebAPIIntegration:
    """Integration tests for full chat flow."""

    @pytest.fixture
    def mock_components(self):
        """Mock all components."""
        mock_assistant = Mock(spec=Assistant)
        mock_assistant.conversation_id = "test-conv-123"
        mock_assistant.respond.return_value = "Hello!"

        mock_store = Mock(spec=ConversationStore)
        mock_store.list_conversations.return_value = [
            {"id": "test-conv-123", "title": "Chat", "created_at": "2024-01-01T00:00:00Z", "updated_at": "2024-01-01T00:00:00Z"},
        ]

        set_test_assistant(mock_assistant)
        set_test_store(mock_store)

        yield {
            "assistant": mock_assistant,
            "store": mock_store,
        }

        set_test_assistant(None)
        set_test_store(None)

    def test_full_chat_flow(self, mock_components):
        """Test complete chat request flow."""
        client = TestClient(test_app)

        # 1. Health check
        assert client.get("/health").status_code == 200

        # 2. Send message
        response = client.post("/chat", json={"message": "Hello"})
        assert response.status_code == 200
        assert response.json()["response"] == "Hello!"

        # 3. Get conversation list
        response = client.get("/conversations")
        assert response.status_code == 200
        assert len(response.json()) == 1
