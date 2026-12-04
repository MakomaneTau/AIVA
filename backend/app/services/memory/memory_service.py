
import re
from datetime import datetime, timezone
from itertools import islice
from sqlite3 import Connection

from fastapi import HTTPException

from app.database.connection import get_db_connection
from app.services.retrieval import search_terms


_FOLLOW_UP = re.compile(
    r"^(?:(?:hey (?:aiva|eva)|please|can you|could you) )*"
    r"(?:why|how so|and then|what next|what else|go on|carry on|keep going|"
    r"continue|tell me more|explain further|elaborate)(?: please)?[.!?]*$"
    r"|\b(?:about|of|on|for|with|from|to|is|does|did|was|will|would|should|can) "
    r"(?:it|that|this|them|those|these)"
    r"(?=[.!?]*$| (?:again|now|then|please|do|work|look|mean|cost|fit|take|run)\b)"
    r"|\b(?:about|of|on|for|with|from|to|is|does|did|was|compare) (?:its|their)\b",
    re.IGNORECASE,
)


def _recent_topic(context: list[dict]) -> set[str]:
    user_messages = (item["content"] for item in reversed(context) if item["role"] == "user")
    for message in islice(user_messages, 4):
        if not _FOLLOW_UP.search(message.strip()) and (terms := set(search_terms(message))):
            return terms
    return set()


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
        limit: int = 5,
        *,
        context: list[dict] | None = None,
    ) -> list[dict]:
        """Rank explicit memories for the current topic or a referential follow-up."""
        query_terms = set(search_terms(query))
        topic_terms = _recent_topic(context or []) if _FOLLOW_UP.search(query.strip()) else query_terms
        if limit <= 0 or not topic_terms:
            return []

        scored_memories = []
        for memory in self.get_memories():
            content_terms = set(search_terms(memory["content"]))
            category = memory["category"]
            category_terms = set(search_terms(category)) if category != "general" else set()
            content_matches = topic_terms & content_terms
            matches = topic_terms & (content_terms | category_terms)
            if matches:
                score = (
                    len(matches),
                    len(content_matches),
                    len(query_terms & content_terms),
                    memory["updated_at"],
                    memory["id"],
                )
                scored_memories.append((score, memory))

        results = []
        seen = set()
        for _, memory in sorted(scored_memories, key=lambda item: item[0], reverse=True):
            content = " ".join(memory["content"].casefold().split())
            if content in seen:
                continue
            seen.add(content)
            results.append(memory)
            if len(results) == limit:
                break
        return results
