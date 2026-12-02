
from datetime import datetime, timezone

from fastapi import HTTPException

from app.database.connection import get_db_connection


class MemoryService:

    def save_memory(self, content: str, category: str = "general"):
        content = content.strip()
        category = category.strip().lower()

        if not content:
            raise HTTPException(
                status_code=400,
                detail="Memory content cannot be empty."
            )

        now = datetime.now(timezone.utc).isoformat()

        with get_db_connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO memories (
                    content, category, created_at, updated_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (content, category, now, now)
            )

            memory_id = cursor.lastrowid

        return {
            "id": memory_id,
            "content": content,
            "category": category,
            "created_at": now
        }

    def get_memories(self):
        with get_db_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, content, category, created_at, updated_at
                FROM memories
                ORDER BY updated_at DESC
                """
            ).fetchall()

        return [dict(row) for row in rows]

    def delete_memory(self, memory_id: int):
        with get_db_connection() as connection:
            cursor = connection.execute(
                "DELETE FROM memories WHERE id = ?",
                (memory_id,)
            )

            if cursor.rowcount == 0:
                raise HTTPException(
                    status_code=404,
                    detail="Memory not found."
                )

        return {
            "message": "Memory deleted successfully.",
            "id": memory_id
        }

    def update_memory(
        self,
        memory_id: int,
        content: str,
        category: str = "general"
    ):
        content = content.strip()
        category = category.strip().lower()

        if not content:
            raise HTTPException(
                status_code=400,
                detail="Memory content cannot be empty."
            )

        now = datetime.now(timezone.utc).isoformat()

        with get_db_connection() as connection:
            cursor = connection.execute(
                """
                UPDATE memories
                SET content = ?, category = ?, updated_at = ?
                WHERE id = ?
                """,
                (content, category, now, memory_id)
            )

            if cursor.rowcount == 0:
                raise HTTPException(
                    status_code=404,
                    detail="Memory not found."
                )

        return {
            "id": memory_id,
            "content": content,
            "category": category,
            "updated_at": now
        }

    def retrieve_relevant_memories(
        self,
        query: str,
        limit: int = 5
    ):
        memories = self.get_memories()

        query_words = {
            word.lower().strip(".,!?;:")
            for word in query.split()
            if len(word) > 2
        }

        scored_memories = []

        for memory in memories:
            content_words = {
                word.lower().strip(".,!?;:")
                for word in memory["content"].split()
                if len(word) > 2
            }

            category_words = set(memory["category"].split())

            score = len(
                query_words & (content_words | category_words)
            )

            if score > 0:
                scored_memories.append((score, memory))

        scored_memories.sort(
            key=lambda item: item[0],
            reverse=True
        )

        return [
            memory for score, memory in scored_memories[:limit]
        ]
