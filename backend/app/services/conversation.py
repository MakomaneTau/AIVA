import httpx
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.database.connection import get_db_connection
from app.services.ai.ollama import OllamaService
from app.core.config import OLLAMA_MODEL
from app.core.system_prompt import AIVA_SYSTEM_PROMPT


class ConversationService:

    def __init__(self):
        self.ai = OllamaService()

    async def chat(self, message: str, session_id: str | None):

        now = datetime.now(timezone.utc).isoformat()

        if session_id is None:
            session_id = str(uuid4())
            history = []

        else:
            with get_db_connection() as connection:

                conversation = connection.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (session_id,)
                ).fetchone()

                if conversation is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Conversation not found"
                    )

                rows = connection.execute(
                    """
                    SELECT role, content
                    FROM messages
                    WHERE conversation_id = ?
                    ORDER BY id ASC
                    """,
                    (session_id,)
                ).fetchall()

                history = [
                    {
                        "role": row["role"],
                        "content": row["content"]
                    }
                    for row in rows
                ]

        messages = [
            {"role": "system", "content": AIVA_SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": message},
        ]

        try:
            answer = await self.ai.generate_response(messages)

        except httpx.TimeoutException:
            raise HTTPException(
                status_code=504,
                detail="AIVA's AI service timed out."
            )

        except httpx.RequestError:
            raise HTTPException(
                status_code=503,
                detail="AIVA cannot connect to the local AI service."
            )
        with get_db_connection() as connection:

            if not history:
                connection.execute(
                    """
                    INSERT INTO conversations
                    (id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        message[:100],
                        now,
                        now
                    )
                )

            else:
                connection.execute(
                    """
                    UPDATE conversations
                    SET updated_at = ?
                    WHERE id = ?
                    """,
                    (now, session_id)
                )

            connection.executemany(
                """
                INSERT INTO messages
                (conversation_id, role, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (session_id, "user", message, now),
                    (session_id, "assistant", answer, now)
                ]
            )

        return {
            "session_id": session_id,
            "response": answer,
            "provider": "ollama",
            "model": OLLAMA_MODEL
        }


    
    def list_conversations(self):

        with get_db_connection() as connection:

            rows = connection.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations
                ORDER BY updated_at DESC
                """
            ).fetchall()

        return [
            dict(row) for row in rows
        ]


    def get_conversation(self, session_id: str):

        with get_db_connection() as connection:

            conversation = connection.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations
                WHERE id = ?
                """,
                (session_id,)
            ).fetchone()

            if conversation is None:
                raise HTTPException(
                    status_code=404,
                    detail="Conversation not found"
                )

            messages = connection.execute(
                """
                SELECT id, role, content, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id ASC
                """,
                (session_id,)
            ).fetchall()

        return {
            "conversation": dict(conversation),
            "messages": [
                dict(message) for message in messages
            ]
        }


    def delete_conversation(self, session_id: str):

        with get_db_connection() as connection:

            conversation = connection.execute(
                """
                SELECT id FROM conversations
                WHERE id = ?
                """,
                (session_id,)
            ).fetchone()

            if conversation is None:
                raise HTTPException(
                    status_code=404,
                    detail="Conversation not found"
                )

            connection.execute(
                "DELETE FROM messages WHERE conversation_id = ?",
                (session_id,)
            )

            connection.execute(
                "DELETE FROM conversations WHERE id = ?",
                (session_id,)
            )

        return {
            "message": "Conversation deleted successfully",
            "session_id": session_id
        }

    
    async def stream_chat(self, message: str, session_id: str | None):

        now = datetime.now(timezone.utc).isoformat()

        if session_id is None:
            session_id = str(uuid4())
            history = []

            with get_db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO conversations
                    (id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (session_id, message[:100], now, now)
                )

        else:
            with get_db_connection() as connection:

                conversation = connection.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (session_id,)
                ).fetchone()

                if conversation is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Conversation not found"
                    )

                rows = connection.execute(
                    """
                    SELECT role, content FROM messages
                    WHERE conversation_id = ?
                    ORDER BY id ASC
                    """,
                    (session_id,)
                ).fetchall()

                history = [dict(row) for row in rows]

        with get_db_connection() as connection:
            connection.execute(
                """
                INSERT INTO messages
                (conversation_id, role, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (session_id, "user", message, now)
            )

        messages = [
            {"role": "system", "content": AIVA_SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": message},
        ]

        answer_parts = []

        try:
            async for chunk in self.ai.generate_stream(messages):
                answer_parts.append(chunk)
                yield {
                    "type": "token",
                    "content": chunk
                }

            answer = "".join(answer_parts)

            with get_db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO messages
                    (conversation_id, role, content, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        "assistant",
                        answer,
                        datetime.now(timezone.utc).isoformat()
                    )
                )

                connection.execute(
                    """
                    UPDATE conversations
                    SET updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        datetime.now(timezone.utc).isoformat(),
                        session_id
                    )
                )

            yield {
                "type": "done",
                "session_id": session_id
            }

        except Exception as error:
            yield {
                "type": "error",
                "message": str(error)
            }


