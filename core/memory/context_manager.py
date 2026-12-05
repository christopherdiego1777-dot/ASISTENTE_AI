"""Intelligent context window management for LLM conversations."""

from __future__ import annotations

import logging
from typing import Any

from .conversation_store import ConversationStore

logger = logging.getLogger(__name__)

# Rough token estimation: 1 token ≈ 4 chars ≈ 0.75 words
CHARS_PER_TOKEN = 4
WORDS_PER_TOKEN = 0.75


class ContextManager:
    """Builds optimal LLM context from conversation history.

    Strategies:
    - Always include system prompt
    - Include recent messages (recency bias)
    - Include semantically relevant messages (relevance bias)
    - Respect token budget with smart truncation
    """

    def __init__(
        self,
        store: ConversationStore,
        *,
        max_tokens: int = 8192,
        reserve_tokens: int = 1000,
        system_prompt: str | None = None,
        relevance_weight: float = 0.7,
        recency_weight: float = 0.3,
    ) -> None:
        self._store = store
        self._max_tokens = max_tokens
        self._reserve_tokens = reserve_tokens
        self._available_tokens = max_tokens - reserve_tokens
        self._system_prompt = system_prompt or (
            "You are a helpful desktop assistant. "
            "Answer concisely and use tools when appropriate."
        )
        self._relevance_weight = relevance_weight
        self._recency_weight = recency_weight

    def build_context(
        self,
        conversation_id: str,
        current_query: str,
        *,
        system_prompt: str | None = None,
    ) -> list[dict[str, str]]:
        """Build the message list for LLM completion.

        Args:
            conversation_id: Conversation to build context for
            current_query: The current user query
            system_prompt: Optional override for system prompt

        Returns:
            List of messages in OpenAI format, ready for LLM
        """
        messages: list[dict[str, str]] = []

        # 1. System prompt (always first)
        messages.append({"role": "system", "content": system_prompt or self._system_prompt})

        # 2. Get relevant historical messages
        history = self._select_relevant_history(conversation_id, current_query)

        # 3. Add historical messages (in chronological order)
        for msg in history:
            messages.append({"role": msg["role"], "content": msg["content"]})

        # 4. Add current query
        messages.append({"role": "user", "content": current_query})

        # 5. Ensure we're within token budget
        messages = self._truncate_to_budget(messages)

        logger.debug(
            "Built context for %s: %d messages, ~%d tokens",
            conversation_id,
            len(messages),
            self._estimate_tokens(messages),
        )
        return messages

    def _select_relevant_history(
        self,
        conversation_id: str,
        query: str,
    ) -> list[dict[str, Any]]:
        """Select the most relevant historical messages."""
        # Get recent messages (recency)
        recent = self._store.get_messages(conversation_id, limit=20)

        if not recent:
            return []

        # Get semantically relevant messages
        relevant = self._store.search_similar(query, k=10, conversation_id=conversation_id)

        # Combine and score
        scored = self._score_messages(recent, relevant, query)

        # Sort by score (highest first) and take top N that fit
        scored.sort(key=lambda x: x["score"], reverse=True)

        # Convert back to message format, maintain chronological order
        selected = [m for m in scored if m["score"] > 0]
        selected.sort(key=lambda x: x["timestamp"])

        return selected

    def _score_messages(
        self,
        recent: list[dict[str, Any]],
        relevant: list[dict[str, Any]],
        query: str,
    ) -> list[dict[str, Any]]:
        """Score messages by recency and relevance."""
        # Create lookup for relevance scores
        relevance_map = {msg["message_id"]: msg["similarity"] for msg in relevant}

        scored = []
        for i, msg in enumerate(recent):
            # Recency score: newer = higher (0 to 1)
            recency_score = 1.0 - (i / max(len(recent), 1))

            # Relevance score from vector search (0 to 1)
            msg_id = msg.get("message_id")
            relevance_score = relevance_map.get(msg_id, 0.0)

            # Combined score
            combined = (
                self._recency_weight * recency_score
                + self._relevance_weight * relevance_score
            )

            scored.append(
                {
                    **msg,
                    "score": combined,
                    "recency_score": recency_score,
                    "relevance_score": relevance_score,
                }
            )

        return scored

    def _truncate_to_budget(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """Truncate messages to fit within token budget.

        Always preserves:
        - System prompt (index 0)
        - Current user query (last message)
        """
        if len(messages) <= 2:
            return messages

        system = messages[0]
        current = messages[-1]
        history = messages[1:-1]

        # Estimate tokens
        system_tokens = self._estimate_tokens([system])
        current_tokens = self._estimate_tokens([current])
        budget = self._available_tokens - system_tokens - current_tokens

        if budget <= 0:
            logger.warning("Token budget too small, keeping only system + current")
            return [system, current]

        # Add history messages until budget exhausted
        kept = []
        used = 0
        for msg in history:
            msg_tokens = self._estimate_tokens([msg])
            if used + msg_tokens > budget:
                break
            kept.append(msg)
            used += msg_tokens

        return [system, *kept, current]

    def _estimate_tokens(self, messages: list[dict[str, str]]) -> int:
        """Rough token estimation for message list."""
        total_chars = sum(len(str(m.get("content", ""))) for m in messages)
        return int(total_chars / CHARS_PER_TOKEN)

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    @property
    def available_tokens(self) -> int:
        return self._available_tokens