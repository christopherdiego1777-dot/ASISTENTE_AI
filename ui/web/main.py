"""FastAPI web server for ASISTENTE_AI with WebSocket streaming."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from core.config import Settings, get_settings
from core.llm_client import LLMClient
from core.memory import ConversationStore, ContextManager
from core.plugin_manager import PluginManager
from core.voice_engine import VoiceEngine
from main import Assistant

logger = logging.getLogger(__name__)

# Global instances (initialized in lifespan)
_assistant: Assistant | None = None
_conversation_store: ConversationStore | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan - startup and shutdown."""
    global _assistant, _conversation_store

    settings = get_settings()

    # Initialize components
    plugins = PluginManager((settings.plugins_path,))
    plugins.discover()

    llm_client = LLMClient(
        base_url=settings.llm_base_url,
        api_key=settings.api_key,
        model=settings.llm_model,
        timeout=settings.llm_timeout_seconds,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
    )

    _conversation_store = ConversationStore(settings.log_path / "conversations.db")

    voice = VoiceEngine(
        language=settings.voice_language,
        rate=settings.voice_rate,
        listen_timeout=settings.voice_listen_timeout,
        phrase_time_limit=settings.voice_phrase_time_limit,
    )

    _assistant = Assistant(
        settings=settings,
        plugins=plugins,
        llm=llm_client,
        conversation_store=_conversation_store,
    )

    logger.info("Web server initialized")
    yield

    # Shutdown
    llm_client.close()
    _conversation_store.close()
    logger.info("Web server shutdown complete")


app = FastAPI(
    title="ASISTENTE_AI Web API",
    description="REST API and WebSocket for ASISTENTE_AI desktop assistant",
    version="0.2.0",
    lifespan=lifespan,
)

# CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", "tauri://localhost"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================== DEPENDENCIES ====================

def get_assistant() -> Assistant:
    """Get the global assistant instance."""
    if _assistant is None:
        raise HTTPException(status_code=503, detail="Assistant not initialized")
    return _assistant


def get_conversation_store() -> ConversationStore:
    """Get the global conversation store."""
    if _conversation_store is None:
        raise HTTPException(status_code=503, detail="Store not initialized")
    return _conversation_store


# ==================== MODELS ====================

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=10000)
    conversation_id: str | None = None


class ChatResponse(BaseModel):
    response: str
    conversation_id: str


class ConversationInfo(BaseModel):
    id: str
    title: str | None
    created_at: str
    updated_at: str


class MessageInfo(BaseModel):
    role: str
    content: str
    timestamp: str
    metadata: dict | None = None


class WSMessage(BaseModel):
    type: str  # "chunk" | "done" | "error"
    content: str | None = None
    conversation_id: str | None = None
    error: str | None = None


# ==================== REST ENDPOINTS ====================

@app.get("/health")
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok", "service": "asistente-ai-web"}


@app.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    assistant: Assistant = Depends(get_assistant),
) -> ChatResponse:
    """Process a chat message and return response."""
    response = assistant.respond(request.message)
    return ChatResponse(
        response=response,
        conversation_id=assistant.conversation_id,
    )


@app.get("/conversations", response_model=list[ConversationInfo])
async def list_conversations(
    store: ConversationStore = Depends(get_conversation_store),
) -> list[ConversationInfo]:
    """List all conversations."""
    conversations = store.list_conversations()
    return [
        ConversationInfo(
            id=c["id"],
            title=c.get("title"),
            created_at=c["created_at"],
            updated_at=c["updated_at"],
        )
        for c in conversations
    ]


@app.get("/conversations/{conversation_id}/messages", response_model=list[MessageInfo])
async def get_conversation_messages(
    conversation_id: str,
    limit: int = 50,
    store: ConversationStore = Depends(get_conversation_store),
) -> list[MessageInfo]:
    """Get messages for a conversation."""
    messages = store.get_messages(conversation_id, limit=limit)
    return [
        MessageInfo(
            role=m["role"],
            content=m["content"],
            timestamp=m["timestamp"],
            metadata=m.get("metadata"),
        )
        for m in messages
    ]


@app.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    store: ConversationStore = Depends(get_conversation_store),
) -> dict[str, bool]:
    """Delete a conversation."""
    deleted = store.delete_conversation(conversation_id)
    return {"deleted": deleted}


# ==================== WEBSOCKET STREAMING ====================

@app.websocket("/ws/chat")
async def websocket_chat(
    websocket: WebSocket,
    assistant: Assistant = Depends(get_assistant),
) -> None:
    """WebSocket endpoint for streaming chat responses."""
    await websocket.accept()
    logger.info("WebSocket connection accepted")

    try:
        while True:
            # Receive message
            data = await websocket.receive_json()

            message = data.get("message", "").strip()
            conversation_id = data.get("conversation_id")

            if not message:
                await websocket.send_json(WSMessage(
                    type="error",
                    error="Empty message",
                ).model_dump())
                continue

            # Switch conversation if provided
            if conversation_id and conversation_id != assistant.conversation_id:
                assistant._conversation_id = conversation_id

            # Stream response
            try:
                # Use the streaming method
                full_response = []
                for chunk in assistant._llm.stream_complete_sync(
                    message,
                    system_prompt=assistant._system_prompt,
                    history=[
                        type("ChatMessage", (), {"role": m["role"], "content": m["content"]})()
                        for m in assistant._context_manager.build_context(
                            assistant.conversation_id, message
                        )[1:-1]
                    ],
                ):
                    full_response.append(chunk)
                    await websocket.send_json(WSMessage(
                        type="chunk",
                        content=chunk,
                        conversation_id=assistant.conversation_id,
                    ).model_dump())

                # Save to memory
                assistant._conversation_store.add_message(
                    assistant.conversation_id, "user", message
                )
                assistant._conversation_store.add_message(
                    assistant.conversation_id, "assistant", "".join(full_response)
                )

                await websocket.send_json(WSMessage(
                    type="done",
                    conversation_id=assistant.conversation_id,
                ).model_dump())

            except Exception as e:
                logger.error("Streaming error: %s", e)
                await websocket.send_json(WSMessage(
                    type="error",
                    error=str(e),
                ).model_dump())

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception as e:
        logger.error("WebSocket error: %s", e)
        try:
            await websocket.send_json(WSMessage(type="error", error=str(e)).model_dump())
        except Exception:
            pass


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)