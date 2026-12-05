"""Unit tests for conversation memory with SQLite + vector search."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator
from unittest.mock import Mock, patch

import pytest

from core.memory.conversation_store import ConversationStore
from core.memory.context_manager import ContextManager


class TestConversationStore:
    """Tests for SQLite-backed conversation storage."""

    @pytest.fixture
    def store(self, tmp_path: Path) -> Iterator[ConversationStore]:
        db_path = tmp_path / "test_conversations.db"
        instance = ConversationStore(db_path)
        yield instance
        instance.close()

    def test_store_and_retrieve_messages(self, store: ConversationStore) -> None:
        """Basic CRUD for conversation messages."""
        store.add_message("conv-1", "user", "Hello")
        store.add_message("conv-1", "assistant", "Hi there!")
        store.add_message("conv-1", "user", "How are you?")

        messages = store.get_messages("conv-1")
        assert len(messages) == 3
        assert messages[0]["role"] == "user"
        assert messages[0]["content"] == "Hello"
        assert "message_id" in messages[0]
        assert "timestamp" in messages[0]
        assert messages[1]["role"] == "assistant"
        assert messages[1]["content"] == "Hi there!"
        assert messages[2]["role"] == "user"
        assert messages[2]["content"] == "How are you?"

    def test_isolated_conversations(self, store: ConversationStore) -> None:
        """Different conversation IDs should be isolated."""
        store.add_message("conv-a", "user", "A message")
        store.add_message("conv-b", "user", "B message")

        assert len(store.get_messages("conv-a")) == 1
        assert len(store.get_messages("conv-b")) == 1
        assert store.get_messages("conv-a")[0]["content"] == "A message"
        assert store.get_messages("conv-b")[0]["content"] == "B message"

    def test_conversation_listing(self, store: ConversationStore) -> None:
        """List all conversations with metadata."""
        store.add_message("conv-1", "user", "First")
        store.add_message("conv-2", "user", "Second")

        conversations = store.list_conversations()
        assert len(conversations) == 2
        ids = {c["id"] for c in conversations}
        assert ids == {"conv-1", "conv-2"}

    def test_delete_conversation(self, store: ConversationStore) -> None:
        """Delete a conversation and its messages."""
        store.add_message("conv-1", "user", "Hello")
        store.add_message("conv-2", "user", "World")

        store.delete_conversation("conv-1")

        assert store.get_messages("conv-1") == []
        assert len(store.get_messages("conv-2")) == 1

    def test_message_limit(self, store: ConversationStore) -> None:
        """Retrieve only the last N messages."""
        for i in range(10):
            store.add_message("conv-1", "user", f"Message {i}")

        messages = store.get_messages("conv-1", limit=3)
        assert len(messages) == 3
        assert messages[0]["content"] == "Message 7"
        assert messages[2]["content"] == "Message 9"

    def test_clear_all(self, store: ConversationStore) -> None:
        """Clear all conversations."""
        store.add_message("conv-1", "user", "Hello")
        store.add_message("conv-2", "user", "World")
        store.clear_all()

        assert store.list_conversations() == []


class TestVectorSearch:
    """Tests for semantic search via ChromaDB."""

    @pytest.fixture
    def store(self, tmp_path: Path) -> Iterator[ConversationStore]:
        db_path = tmp_path / "test_conversations.db"
        # Use a separate chroma dir for testing
        chroma_path = tmp_path / "chroma"
        instance = ConversationStore(db_path, chroma_path=chroma_path)
        yield instance
        instance.close()

    def test_semantic_search_finds_relevant(self, store: ConversationStore) -> None:
        """Vector search should find semantically similar messages."""
        store.add_message("conv-1", "user", "How to configure Python logging")
        store.add_message("conv-1", "assistant", "Use logging.basicConfig")
        store.add_message("conv-1", "user", "Best practices for error handling")
        store.add_message("conv-1", "assistant", "Use try/except with specific exceptions")

        results = store.search_similar("python logging configuration", k=2)
        assert len(results) == 2
        # Should find the logging-related messages
        contents = [r["content"] for r in results]
        assert any("logging" in c.lower() for c in contents)

    def test_search_respects_conversation_boundary(self, store: ConversationStore) -> None:
        """Search can be limited to a specific conversation."""
        store.add_message("conv-a", "user", "Python asyncio tutorial")
        store.add_message("conv-b", "user", "JavaScript promises guide")

        results = store.search_similar("asyncio", k=5, conversation_id="conv-a")
        assert len(results) == 1
        assert results[0]["conversation_id"] == "conv-a"

    def test_empty_search_returns_empty(self, store: ConversationStore) -> None:
        """Search on empty store returns empty list."""
        results = store.search_similar("anything", k=5)
        assert results == []


class TestContextManager:
    """Tests for intelligent context window management."""

    @pytest.fixture
    def store(self, tmp_path: Path) -> Iterator[ConversationStore]:
        db_path = tmp_path / "test_conversations.db"
        instance = ConversationStore(db_path)
        yield instance
        instance.close()

    @pytest.fixture
    def context_manager(self, store: ConversationStore) -> ContextManager:
        return ContextManager(store, max_tokens=4000, reserve_tokens=500)

    def test_build_context_includes_recent_messages(self, context_manager: ContextManager) -> None:
        """Context includes recent conversation history."""
        store = context_manager._store
        store.add_message("conv-1", "user", "First message")
        store.add_message("conv-1", "assistant", "First response")
        store.add_message("conv-1", "user", "Second message")

        context = context_manager.build_context("conv-1", "Current query")

        assert len(context) >= 3  # system + history + current
        assert context[-1]["role"] == "user"
        assert context[-1]["content"] == "Current query"

    def test_context_respects_token_limit(self, context_manager: ContextManager) -> None:
        """Context should not exceed token budget."""
        store = context_manager._store
        # Add many messages
        for i in range(20):
            store.add_message("conv-1", "user", f"Message {i} " * 50)  # ~100 tokens each

        context = context_manager.build_context("conv-1", "Query")

        # Should fit within max_tokens - reserve_tokens
        estimated_tokens = sum(len(str(m).split()) * 1.3 for m in context)
        assert estimated_tokens < context_manager._max_tokens

    def test_context_includes_relevant_history(self, context_manager: ContextManager) -> None:
        """When history is long, include semantically relevant messages."""
        store = context_manager._store
        store.add_message("conv-1", "user", "How to setup Docker")
        store.add_message("conv-1", "assistant", "Install Docker Desktop...")
        store.add_message("conv-1", "user", "What about Kubernetes")
        store.add_message("conv-1", "assistant", "Use kubectl...")
        # Many unrelated messages
        for i in range(10):
            store.add_message("conv-1", "user", f"Random topic {i}")

        context = context_manager.build_context("conv-1", "Docker compose help")

        # Should include Docker-related messages
        docker_mentions = sum(1 for m in context if "docker" in str(m).lower())
        assert docker_mentions >= 2

    def test_new_conversation_gets_system_prompt(self, context_manager: ContextManager) -> None:
        """New conversations start with system prompt."""
        context = context_manager.build_context("brand-new", "Hello")

        assert len(context) >= 1
        assert context[0]["role"] == "system"
        assert "assistant" in context[0]["content"].lower()


class TestMemoryIntegration:
    """Integration tests for memory in the assistant flow."""

    @pytest.fixture
    def store(self, tmp_path: Path) -> Iterator[ConversationStore]:
        db_path = tmp_path / "test_conversations.db"
        chroma_path = tmp_path / "chroma"
        instance = ConversationStore(db_path, chroma_path=chroma_path)
        yield instance
        instance.close()

    def test_full_conversation_flow(self, store: ConversationStore) -> None:
        """Simulate a multi-turn conversation with memory."""
        # Turn 1
        store.add_message("conv-1", "user", "My name is Diego")
        store.add_message("conv-1", "assistant", "Nice to meet you, Diego!")

        # Turn 2
        store.add_message("conv-1", "user", "What's my name?")
        store.add_message("conv-1", "assistant", "Your name is Diego.")

        # Turn 3 - semantic search should find the name
        results = store.search_similar("user name", k=3, conversation_id="conv-1")
        assert len(results) >= 1
        assert any("Diego" in r["content"] for r in results)

    def test_cross_conversation_knowledge(self, store: ConversationStore) -> None:
        """Knowledge from one conversation can inform another."""
        store.add_message("conv-1", "user", "I prefer dark mode")
        store.add_message("conv-1", "assistant", "Noted, dark mode preferred")

        # New conversation - can search across all
        results = store.search_similar("dark mode preference", k=3)
        assert len(results) >= 1
        assert any("dark mode" in r["content"].lower() for r in results)
