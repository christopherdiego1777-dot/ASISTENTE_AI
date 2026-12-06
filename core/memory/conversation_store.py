"""SQLite + ChromaDB backed conversation storage with semantic search."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# chromadb's optional PostHog telemetry is broken in some releases: even with
# anonymized_telemetry=False it logs noisy ERROR lines ("capture() takes 1
# positional argument"). Silence only that logger, which carries no value and
# makes a healthy run look like it failed.
logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

# Embedding model for semantic search
_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class ConversationStore:
    """Persistent conversation storage with vector search capabilities.

    Uses SQLite for structured message storage and ChromaDB for
    semantic similarity search across conversations.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        chroma_path: Path | None = None,
        embedding_model: str = _EMBEDDING_MODEL,
        lazy_indexing: bool = False,
    ) -> None:
        self._db_path = Path(db_path)
        self._chroma_path = chroma_path or self._db_path.parent / "chroma"
        self._embedding_model_name = embedding_model
        self._lazy_indexing = lazy_indexing

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._chroma_path.mkdir(parents=True, exist_ok=True)

        self._init_db()
        self._chroma: Any | None = None
        self._collection: Any | None = None
        self._chroma_lock = threading.Lock()
        self._embedder: Any | None = None
        self._embedder_lock = threading.Lock()

    def _get_collection(self) -> Any:
        """Initialize ChromaDB only when the vector index is first needed."""
        if self._collection is None:
            with self._chroma_lock:
                if self._collection is None:
                    self._init_chroma()
        return self._collection

    def _get_embedder(self) -> Any:
        """Load the embedding model only when semantic search is first used."""
        if self._embedder is None:
            with self._embedder_lock:
                if self._embedder is None:
                    from sentence_transformers import SentenceTransformer

                    try:
                        # Warm starts should not wait on a HuggingFace network check.
                        self._embedder = SentenceTransformer(
                            self._embedding_model_name, local_files_only=True
                        )
                    except Exception:
                        self._embedder = SentenceTransformer(self._embedding_model_name)
        return self._embedder

    def warm_up(self) -> None:
        """Preload ChromaDB and the embedding model in the background."""
        try:
            self._get_collection()
            self._get_embedder()
        except Exception:
            logger.warning("The memory backend could not be preloaded", exc_info=True)

    def _init_db(self) -> None:
        """Initialize SQLite schema."""
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    metadata TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    metadata TEXT,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_conv_id
                ON messages(conversation_id)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_timestamp
                ON messages(timestamp)
            """)

    def _init_chroma(self) -> None:
        """Initialize ChromaDB client and collection with auto-recovery."""
        import os

        import chromadb
        from chromadb.config import Settings as ChromaSettings

        os.environ["CHROMA_TELEMETRY"] = "FALSE"
        os.environ["ANONYMIZED_TELEMETRY"] = "FALSE"

        max_retries = 3
        for attempt in range(max_retries):
            try:
                self._chroma = chromadb.PersistentClient(
                    path=str(self._chroma_path),
                    settings=ChromaSettings(
                        anonymized_telemetry=False,
                        allow_reset=True,
                    ),
                )
                self._collection = self._chroma.get_or_create_collection(
                    name="conversation_messages",
                    metadata={"hnsw:space": "cosine"},
                )
                return
            except (KeyError, ValueError, RuntimeError) as e:
                logger.warning(f"ChromaDB init attempt {attempt + 1} failed: {e}")
                if attempt < max_retries - 1:
                    # Try to reset the chroma directory
                    import shutil
                    if self._chroma_path.exists():
                        with suppress(Exception):
                            shutil.rmtree(self._chroma_path)
                    self._chroma_path.mkdir(parents=True, exist_ok=True)
                else:
                    # Last resort: use in-memory client
                    logger.warning("ChromaDB persistent failed, falling back to in-memory")
                    self._chroma = chromadb.Client(
                        settings=ChromaSettings(anonymized_telemetry=False)
                    )
                    self._collection = self._chroma.get_or_create_collection(
                        name="conversation_messages",
                        metadata={"hnsw:space": "cosine"},
                    )
                    return
            except Exception as e:
                logger.error(f"ChromaDB unexpected error: {e}")
                if attempt == max_retries - 1:
                    raise

    @contextmanager
    def _conn(self) -> Any:
        """Context manager for SQLite connections."""
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ==================== MESSAGE OPERATIONS ====================

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Add a message to a conversation and index it for search."""
        timestamp = datetime.now(timezone.utc).isoformat()

        with self._conn() as conn:
            # Ensure conversation exists
            conn.execute(
                """
                INSERT OR IGNORE INTO conversations (id, created_at, updated_at)
                VALUES (?, ?, ?)
            """,
                (conversation_id, timestamp, timestamp),
            )
            conn.execute(
                """
                UPDATE conversations SET updated_at = ? WHERE id = ?
            """,
                (timestamp, conversation_id),
            )

            # Insert message
            cursor = conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, timestamp, metadata)
                VALUES (?, ?, ?, ?, ?)
            """,
                (
                    conversation_id,
                    role,
                    content,
                    timestamp,
                    json.dumps(metadata) if metadata else None,
                ),
            )
            message_id = cursor.lastrowid

        # Index in ChromaDB for semantic search
        self._index_message(message_id, conversation_id, role, content, timestamp)

        logger.debug("Added message %d to conversation %s", message_id, conversation_id)
        return message_id

    def _index_message(
        self,
        message_id: int,
        conversation_id: str,
        role: str,
        content: str,
        timestamp: str,
    ) -> None:
        """Add message to vector index."""
        if self._lazy_indexing and self._embedder is None:
            return
        try:
            embedding = self._get_embedder().encode(content).tolist()
            self._get_collection().add(
                ids=[f"msg_{message_id}"],
                embeddings=[embedding],
                documents=[content],
                metadatas=[
                    {
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "role": role,
                        "timestamp": timestamp,
                    }
                ],
            )
        except Exception as e:
            logger.warning("Failed to index message %d: %s", message_id, e)

    def get_messages(
        self,
        conversation_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Retrieve messages for a conversation, newest first."""
        with self._conn() as conn:
            query = """
                SELECT id, role, content, timestamp, metadata
                FROM messages
                WHERE conversation_id = ?
                ORDER BY timestamp DESC
            """
            params: list[Any] = [conversation_id]
            if limit is not None:
                query += " LIMIT ? OFFSET ?"
                params.extend([limit, offset])

            rows = conn.execute(query, params).fetchall()

        # Return in chronological order (oldest first)
        messages = []
        for row in reversed(rows):
            msg = {
                "message_id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "timestamp": row["timestamp"],
            }
            if row["metadata"]:
                msg["metadata"] = json.loads(row["metadata"])
            messages.append(msg)
        return messages

    # ==================== CONVERSATION OPERATIONS ====================

    def list_conversations(self) -> list[dict[str, Any]]:
        """List all conversations with metadata."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT id, title, created_at, updated_at, metadata
                FROM conversations
                ORDER BY updated_at DESC
            """
            ).fetchall()

        return [
            {
                "id": row["id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "metadata": json.loads(row["metadata"]) if row["metadata"] else {},
            }
            for row in rows
        ]

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        """Get conversation metadata by ID."""
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT id, title, created_at, updated_at, metadata
                FROM conversations
                WHERE id = ?
            """,
                (conversation_id,),
            ).fetchone()

        if not row:
            return None
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "metadata": json.loads(row["metadata"]) if row["metadata"] else {},
        }

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation and all its messages."""
        # Get message IDs for vector index cleanup BEFORE deleting from SQLite
        msg_ids: list[int] = []
        with self._conn() as conn:
            msg_rows = conn.execute(
                "SELECT id FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchall()
            msg_ids = [row["id"] for row in msg_rows]

        with self._conn() as conn:
            # Explicitly delete messages first (SQLite FK not always enforced)
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            cursor = conn.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            deleted = cursor.rowcount > 0

        if deleted:
            # Remove from vector index only if it was already initialized.
            try:
                if msg_ids and self._collection is not None:
                    ids = [f"msg_{mid}" for mid in msg_ids]
                    self._collection.delete(ids=ids)
            except Exception as e:
                logger.warning("Failed to remove from vector index: %s", e)

        return deleted

    def clear_all(self) -> None:
        """Delete all conversations and messages."""
        with self._conn() as conn:
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM conversations")

        # Clear vector index
        try:
            self._get_collection()
            self._chroma.delete_collection("conversation_messages")
            self._collection = self._chroma.get_or_create_collection(
                name="conversation_messages",
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as e:
            logger.warning("Failed to clear vector index: %s", e)

    # ==================== SEMANTIC SEARCH ====================

    def search_similar(
        self,
        query: str,
        *,
        k: int = 5,
        conversation_id: str | None = None,
        min_similarity: float = 0.3,
    ) -> list[dict[str, Any]]:
        """Search for semantically similar messages.

        Args:
            query: Search query text
            k: Maximum number of results
            conversation_id: Optional filter to specific conversation
            min_similarity: Minimum cosine similarity (0-1)

        Returns:
            List of matching messages with similarity scores
        """
        try:
            query_embedding = self._get_embedder().encode(query).tolist()

            where = {}
            if conversation_id:
                where["conversation_id"] = conversation_id

            results = self._get_collection().query(
                query_embeddings=[query_embedding],
                n_results=k,
                where=where if where else None,
                include=["documents", "metadatas", "distances"],
            )

            matches = []
            if results["ids"] and results["ids"][0]:
                for i, _msg_id in enumerate(results["ids"][0]):
                    distance = results["distances"][0][i]
                    similarity = 1 - distance  # Cosine distance to similarity
                    if similarity >= min_similarity:
                        metadata = results["metadatas"][0][i]
                        matches.append(
                            {
                                "message_id": metadata["message_id"],
                                "conversation_id": metadata["conversation_id"],
                                "role": metadata["role"],
                                "content": results["documents"][0][i],
                                "timestamp": metadata["timestamp"],
                                "similarity": similarity,
                            }
                        )

            return matches

        except Exception as e:
            logger.error("Semantic search failed: %s", e)
            return []

    def close(self) -> None:
        """Close connections."""
        # ChromaDB client doesn't need explicit close
        pass


def generate_conversation_id() -> str:
    """Generate a new unique conversation ID."""
    return str(uuid.uuid4())[:8]