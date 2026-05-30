"""Mem0-backed memory layer (local mode, SQLite + sentence-transformers).

Mem0 provides extraction (LLM picks salient facts from a turn) plus semantic
recall. We run it in fully-local mode: SQLite for storage, a local
sentence-transformer for embeddings, and our existing Ollama instance as the
extraction LLM. No data leaves the machine.

If Mem0 cannot be imported (e.g. install failed), we degrade to a simple SQLite
key-value store so the rest of Jarvis still works.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)


class Memory:
    """High-level memory API used by brain, tasks, and dashboard."""

    def __init__(
        self,
        db_path: Path | str,
        ollama_model: str = "deepseek-r1:8b",
        ollama_base_url: str = "http://localhost:11434",
        embedder_model: str = "all-MiniLM-L6-v2",
        max_per_context: int = 15,
        user_id: str = "jarvis_user",
    ):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_id = user_id
        self.max_per_context = max_per_context
        self._mem0: Optional[Any] = None
        self._fallback_conn: Optional[sqlite3.Connection] = None

        try:
            from mem0 import Memory as Mem0Memory  # type: ignore

            cfg = {
                "llm": {
                    "provider": "ollama",
                    "config": {
                        "model": ollama_model,
                        "ollama_base_url": ollama_base_url,
                        "temperature": 0.1,
                    },
                },
                "embedder": {
                    "provider": "huggingface",
                    "config": {"model": embedder_model},
                },
                "vector_store": {
                    "provider": "chroma",
                    "config": {
                        "collection_name": "jarvis_memories",
                        "path": str(self.db_path.parent / "chroma"),
                    },
                },
                "history_db_path": str(self.db_path),
            }
            self._mem0 = Mem0Memory.from_config(cfg)
            log.info("Memory: Mem0 initialized (local mode)")
        except Exception as exc:
            log.warning("Mem0 unavailable, falling back to plain SQLite: %s", exc)
            self._init_fallback()

    # ------------------------------------------------------------------
    # Fallback store
    # ------------------------------------------------------------------
    def _init_fallback(self) -> None:
        """Plain SQLite store used when Mem0 cannot load. No semantic search."""
        self._fallback_conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._fallback_conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                memory TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._fallback_conn.commit()

    # ------------------------------------------------------------------
    # Public async API (offloads sync calls to a thread).
    # ------------------------------------------------------------------
    async def add_memory(
        self, user_input: str, assistant_reply: str, user_id: Optional[str] = None
    ) -> None:
        """Extract and persist facts from a chat turn."""
        uid = user_id or self.user_id
        await asyncio.to_thread(self._add_memory_sync, user_input, assistant_reply, uid)

    def _add_memory_sync(self, user_input: str, assistant_reply: str, uid: str) -> None:
        if self._mem0 is not None:
            messages = [
                {"role": "user", "content": user_input},
                {"role": "assistant", "content": assistant_reply},
            ]
            try:
                self._mem0.add(messages, user_id=uid)
            except Exception as exc:
                log.warning("Mem0 add failed: %s", exc)
            return

        # Fallback: store the raw user input as a memory string.
        assert self._fallback_conn is not None
        self._fallback_conn.execute(
            "INSERT INTO memories(id, user_id, memory, created_at) VALUES(?,?,?,?)",
            (str(uuid.uuid4()), uid, user_input, datetime.utcnow().isoformat()),
        )
        self._fallback_conn.commit()

    async def get_relevant_memories(
        self, query: str, limit: Optional[int] = None
    ) -> list[dict[str, Any]]:
        """Semantic search; returns up to `limit` memories sorted by relevance."""
        n = limit or self.max_per_context
        return await asyncio.to_thread(self._search_sync, query, n)

    def _search_sync(self, query: str, limit: int) -> list[dict[str, Any]]:
        if self._mem0 is not None:
            try:
                result = self._mem0.search(query=query, user_id=self.user_id, limit=limit)
                return self._normalize(result)
            except Exception as exc:
                log.warning("Mem0 search failed: %s", exc)
                return []

        assert self._fallback_conn is not None
        # Naive LIKE search; better than nothing in fallback mode.
        rows = self._fallback_conn.execute(
            "SELECT id, memory, created_at FROM memories "
            "WHERE user_id=? AND memory LIKE ? "
            "ORDER BY created_at DESC LIMIT ?",
            (self.user_id, f"%{query}%", limit),
        ).fetchall()
        return [
            {"id": r[0], "memory": r[1], "created_at": r[2]} for r in rows
        ]

    async def get_all_memories(self) -> list[dict[str, Any]]:
        """Return every memory for this user (used by the dashboard)."""
        return await asyncio.to_thread(self._all_sync)

    def _all_sync(self) -> list[dict[str, Any]]:
        if self._mem0 is not None:
            try:
                result = self._mem0.get_all(filters={"user_id": self.user_id})
                return self._normalize(result)
            except Exception as exc:
                log.warning("Mem0 get_all failed: %s", exc)
                return []
        assert self._fallback_conn is not None
        rows = self._fallback_conn.execute(
            "SELECT id, memory, created_at FROM memories WHERE user_id=? "
            "ORDER BY created_at DESC",
            (self.user_id,),
        ).fetchall()
        return [{"id": r[0], "memory": r[1], "created_at": r[2]} for r in rows]

    async def delete_memory(self, memory_id: str) -> bool:
        """Remove a memory by id. Returns True on success."""
        return await asyncio.to_thread(self._delete_sync, memory_id)

    def _delete_sync(self, memory_id: str) -> bool:
        if self._mem0 is not None:
            try:
                self._mem0.delete(memory_id=memory_id)
                return True
            except Exception as exc:
                log.warning("Mem0 delete failed: %s", exc)
                return False
        assert self._fallback_conn is not None
        cur = self._fallback_conn.execute(
            "DELETE FROM memories WHERE id=?", (memory_id,)
        )
        self._fallback_conn.commit()
        return cur.rowcount > 0

    async def search_memories(self, query: str) -> list[dict[str, Any]]:
        """Alias for get_relevant_memories — kept for API clarity."""
        return await self.get_relevant_memories(query, limit=50)

    async def format_memory_context(self, query: str = "") -> str:
        """Return a bullet-list string suitable for injection into the system prompt."""
        items = await self.get_relevant_memories(query or "user profile preferences",
                                                  limit=self.max_per_context)
        if not items:
            return ""
        bullets = []
        for item in items:
            text = item.get("memory") or item.get("text") or ""
            text = text.strip()
            if text:
                bullets.append(f"- {text}")
        return "\n".join(bullets)

    async def get_memory_summary(self) -> str:
        """Short natural-language summary of what Jarvis knows about the user."""
        items = await self.get_all_memories()
        if not items:
            return "I don't have any persistent memories about you yet."
        top = items[: self.max_per_context]
        lines = [item.get("memory") or item.get("text") or "" for item in top]
        lines = [ln for ln in lines if ln]
        if not lines:
            return "No memory content available."
        return "What I currently know:\n" + "\n".join(f"- {l}" for l in lines)

    # ------------------------------------------------------------------
    @staticmethod
    def _normalize(result: Any) -> list[dict[str, Any]]:
        """Normalize Mem0's evolving return shape into a flat list of dicts."""
        if result is None:
            return []
        if isinstance(result, dict):
            if "results" in result and isinstance(result["results"], list):
                return result["results"]
            if "memories" in result and isinstance(result["memories"], list):
                return result["memories"]
        if isinstance(result, list):
            return result
        return []
