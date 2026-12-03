
from datetime import datetime, timezone
from sqlite3 import Connection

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
            return self._get_memories(connection)

    @staticmethod
    def _get_memories(connection: Connection) -> list[dict]:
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
            self._delete_memory(connection, memory_id)

        return {
            "message": "Memory deleted successfully.",
            "id": memory_id
        }

    @staticmethod
    def _delete_memory(connection: Connection, memory_id: int):
        cursor = connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Memory not found.")

    @staticmethod
    def _normalize_phrase(text: str) -> str:
        words = (word.rstrip(".,!?;:") for word in text.casefold().replace("’", "'").split())
        return " ".join(word for word in words if word)

    def forget_matching_memory(self, content: str) -> list[dict]:
        """Return the best matches and delete the memory when there is exactly one."""
        phrase = self._normalize_phrase(content)
        if not phrase:
            return []

        with get_db_connection() as connection:
            # Keep the match and delete together so a concurrent edit cannot change the result.
            connection.execute("BEGIN IMMEDIATE")
            exact_matches = []
            partial_matches = []
            for memory in self._get_memories(connection):
                saved = self._normalize_phrase(memory["content"])
                if saved == phrase:
                    exact_matches.append(memory)
                elif f" {phrase} " in f" {saved} ":
                    partial_matches.append(memory)

            matches = exact_matches or partial_matches
            if len(matches) == 1:
                self._delete_memory(connection, matches[0]["id"])
            return matches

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
