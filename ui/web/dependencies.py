"""FastAPI dependencies for ASISTENTE_AI web server."""

from __future__ import annotations

from main import Assistant

from core.memory import ConversationStore


def get_assistant() -> Assistant:
    """Get the global assistant instance."""
    from ui.web.main import _assistant
    if _assistant is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Assistant not initialized")
    return _assistant


def get_conversation_store() -> ConversationStore:
    """Get the global conversation store."""
    from ui.web.main import _conversation_store
    if _conversation_store is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Store not initialized")
    return _conversation_store