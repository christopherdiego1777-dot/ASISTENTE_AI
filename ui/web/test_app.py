"""Test FastAPI app without lifespan for unit testing."""

from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from core.memory import ConversationStore
from main import Assistant


# Test app without lifespan
test_app = FastAPI(title="ASISTENTE_AI Test API")

test_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Test globals
_test_assistant: Assistant | None = None
_test_store: ConversationStore | None = None


def set_test_assistant(assistant: Assistant) -> None:
    global _test_assistant
    _test_assistant = assistant


def set_test_store(store: ConversationStore) -> None:
    global _test_store
    _test_store = store


def get_test_assistant() -> Assistant:
    if _test_assistant is None:
        raise HTTPException(status_code=503, detail="Assistant not initialized")
    return _test_assistant


def get_test_store() -> ConversationStore:
    if _test_store is None:
        raise HTTPException(status_code=503, detail="Store not initialized")
    return _test_store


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
    type: str
    content: str | None = None
    conversation_id: str | None = None
    error: str | None = None


# ==================== REST ENDPOINTS ====================

@test_app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "asistente-ai-web"}


@test_app.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    assistant: Assistant = Depends(get_test_assistant),
) -> ChatResponse:
    response = assistant.respond(request.message)
    return ChatResponse(
        response=response,
        conversation_id=assistant.conversation_id,
    )


@test_app.get("/conversations", response_model=list[ConversationInfo])
async def list_conversations(
    store: ConversationStore = Depends(get_test_store),
) -> list[ConversationInfo]:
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


@test_app.get("/conversations/{conversation_id}/messages", response_model=list[MessageInfo])
async def get_conversation_messages(
    conversation_id: str,
    limit: int = 50,
    store: ConversationStore = Depends(get_test_store),
) -> list[MessageInfo]:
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


@test_app.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    store: ConversationStore = Depends(get_test_store),
) -> dict[str, bool]:
    deleted = store.delete_conversation(conversation_id)
    return {"deleted": deleted}


# ==================== WEBSOCKET STREAMING ====================

@test_app.websocket("/ws/chat")
async def websocket_chat(
    websocket: WebSocket,
    assistant: Assistant = Depends(get_test_assistant),
) -> None:
    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_json()
            message = data.get("message", "").strip()
            conversation_id = data.get("conversation_id")

            if not message:
                await websocket.send_json(WSMessage(
                    type="error",
                    error="Empty message",
                ).model_dump())
                continue

            if conversation_id and conversation_id != assistant.conversation_id:
                assistant._conversation_id = conversation_id

            try:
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
                await websocket.send_json(WSMessage(
                    type="error",
                    error=str(e),
                ).model_dump())

    except WebSocketDisconnect:
        pass
    except Exception:
        pass