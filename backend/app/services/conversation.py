import httpx
import re
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.database.connection import get_db_connection
from app.services.ai.ollama import OllamaService
from app.core.config import OLLAMA_MODEL
from app.core.system_prompt import AIVA_SYSTEM_PROMPT
from app.services.memory.memory_service import MemoryService


class ConversationService:

    topic_request = re.compile(
        r"(?:(?:do you )?remember|(?:can you )?(?:find|search for|look up)) "
        r"(?:(?:a|the|our|that|my) )?(?:conversation|chat|thread) (?:about|on) (?P<topic>.+)"
        r"|(?:do you )?remember (?:that|the) (?P<item>.+?) (?:that )?i asked you to .+"
    )

    def __init__(self):
        self.ai = OllamaService()
        self.memory = MemoryService()

    @staticmethod
    def normalize(text):
        return re.sub(r"[^\w']+", " ", text.casefold().replace("’", "'")).strip()

    def normalize_request(self, text):
        return re.sub(r"^(?:hey (?:aiva|eva) |please |um |uh |can you |could you )+", "", self.normalize(text))

    def previous_prompts(self, message: str, session_id: str) -> str | None:
        request = self.normalize_request(message)
        topic_match = self.topic_request.fullmatch(request)
        if topic_match:
            topic = topic_match["topic"] or topic_match["item"]
            return self.find_saved_prompts(topic)
        list_request = (
            r"(?:and )?(?:(?:give|gave|show|get|read|list)(?: me)? )?"
            r"(?:a list of )?(?:(?:all|the|my|our) )*"
            r"(?:(?:previous|past|earlier|saved|prior|older) )?(?:conversations|chats|threads)"
            r"(?: (?:we|you|i)(?:'ve| have)? had)?(?: please)?"
        )
        selection = re.fullmatch(r"read (?:the )?(?:chat|conversation) (?:called|titled) (.+)", request)
        if selection or re.fullmatch(list_request, request):
            chats = [chat for chat in self.list_conversations() if chat["id"] != session_id]
            if not chats:
                return "There are no other saved conversations yet."
            if selection:
                for chat in chats:
                    if self.normalize(chat["title"] or "Untitled") == selection[1]:
                        messages = self.get_conversation(chat["id"])["messages"]
                        prompts = [item for item in messages if item["role"] == "user"]
                        return self.format_prompts(f'Your prompts from “{chat["title"] or "Untitled"}”', prompts)
                return "I couldn't find a saved chat with that title. Say ‘previous conversations’ to hear the list."
            lines = ["Your previous conversations, most recent first."]
            for chat in chats:
                lines.append(f'{chat["updated_at"][:10]} — {chat["title"] or "Untitled"}')
            lines.append("Say ‘read the chat called’ followed by its title. For repeated titles, I’ll read the most recent.")
            return "\n".join(lines)
        previous = r"(?:previous|last|prior|earlier)"
        thread = rf"{previous} (?:conversation|chat|thread)"
        lookup = (
            rf"(?:(?:show|list|read|get|retrieve|recall)(?: me)? )?"
            rf"(?:(?:my|the|our) )?(?:{thread}|{previous} prompts|"
            rf"(?:prompts|messages)(?: i (?:sent|made))? (?:from|in) (?:my |the |our )?{thread})"
        )
        spoken_lookup = (
            rf"(?:what did i (?:ask|say) (?:in|during) (?:my |the |our )?{thread}|"
            rf"(?:get|show|list)(?: me)? (?:the |my )?(?:chats|messages|prompts) from "
            rf"(?:the |my )?(?:other )?{previous} (?:messages|chats|conversations)|"
            rf"i want (?:something )?(?:uh )?(?:my )?{previous} prompts(?: (?:that )?i (?:made|sent))?)"
        )
        if not re.fullmatch(lookup, request) and not re.fullmatch(spoken_lookup, request):
            return None

        with get_db_connection() as connection:
            conversation = connection.execute(
                """
                SELECT id, title FROM conversations
                WHERE id <> ? AND EXISTS (
                    SELECT 1 FROM messages
                    WHERE conversation_id = conversations.id AND role = 'user'
                )
                ORDER BY updated_at DESC, id DESC LIMIT 1
                """,
                (session_id,)
            ).fetchone()
            if conversation is None:
                return "There are no other saved conversations with prompts yet."
            prompts = connection.execute(
                """
                SELECT content FROM messages
                WHERE conversation_id = ? AND role = 'user' ORDER BY id
                """,
                (conversation["id"],)
            ).fetchall()
        return self.format_prompts(f'Your prompts from the most recent other conversation, “{conversation["title"]}”', prompts)

    @staticmethod
    def format_prompts(heading, prompts):
        lines = [heading]
        lines.extend(f"{number}. {row['content']}" for number, row in enumerate(prompts, 1))
        return "\n".join(lines)

    def find_saved_prompts(self, topic):
        topic_pattern = re.compile(rf"(?<!\w){re.escape(topic)}(?!\w)")
        with get_db_connection() as connection:
            candidates = connection.execute(
                """
                SELECT conversations.title, messages.content, messages.created_at
                FROM messages
                JOIN conversations ON conversations.id = messages.conversation_id
                WHERE messages.role = 'user'
                ORDER BY messages.id DESC
                """
            ).fetchall()

        matches = []
        seen = set()
        for row in candidates:
            prompt = self.normalize_request(row["content"])
            if prompt in seen or self.topic_request.fullmatch(prompt) or not topic_pattern.search(prompt):
                continue
            seen.add(prompt)
            matches.append(f'{row["title"] or "Untitled"}, {row["created_at"][:10]} — “{row["content"]}”')
            if len(matches) == 5:
                break
        if not matches:
            return f'I couldn’t find a saved prompt that mentions “{topic}”. Do you remember another word from it?'
        return "\n".join([f'Saved prompts that mention “{topic}”, most recent first.', *matches])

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


        relevant_memories = self.memory.retrieve_relevant_memories(
            message,
            limit=5
        )

        memory_context = ""

        if relevant_memories:
            memory_items = "\n".join(
                f"- {memory['content']}"
                for memory in relevant_memories
            )

            memory_context = f"""

        RELEVANT LONG-TERM MEMORIES

        The following information was explicitly saved for future
        conversations. Use it when relevant to the user's request.

        {memory_items}

        Do not force memories into unrelated answers.
        """

        messages = [
            {
                "role": "system",
                "content": AIVA_SYSTEM_PROMPT + memory_context
            },
            *history,
            {
                "role": "user",
                "content": message
            }
        ]

        try:
            answer = self.previous_prompts(message, session_id)
            if answer is None:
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
                ORDER BY updated_at DESC, id DESC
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


        relevant_memories = self.memory.retrieve_relevant_memories(
            message,
            limit=5
        )

        memory_context = ""

        if relevant_memories:
            memory_items = "\n".join(
                f"- {memory['content']}"
                for memory in relevant_memories
            )

            memory_context = f"""

        RELEVANT LONG-TERM MEMORIES

        The following information was explicitly saved for future
        conversations. Use it when relevant to the user's request.

        {memory_items}

        Do not force memories into unrelated answers.
        """

        messages = [
            {
                "role": "system",
                "content": AIVA_SYSTEM_PROMPT + memory_context
            },
            *history,
            {
                "role": "user",
                "content": message
            }
        ]


        answer_parts = []

        try:
            answer = self.previous_prompts(message, session_id)
            if answer is None:
                async for chunk in self.ai.generate_stream(messages):
                    answer_parts.append(chunk)
                    yield {"type": "token", "content": chunk}
                answer = "".join(answer_parts)
            else:
                yield {"type": "token", "content": answer}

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


