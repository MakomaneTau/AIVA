import json
import re
from datetime import datetime, timezone
from uuid import uuid4

import anyio
import httpx
from fastapi import HTTPException

from app.database.connection import get_db_connection, get_messages, insert_messages
from app.services.ai.ollama import OllamaService
from app.core.config import OLLAMA_MODEL
from app.core.system_prompt import AIVA_SYSTEM_PROMPT
from app.services.memory.memory_commands import MemoryCommandService
from app.services.memory.memory_service import MemoryService
from app.services.tools.tool_setup import create_tool_executor
from app.services.ai.tool_schema import convert_registry_to_ollama_tools


TOOL_ITERATION_LIMIT = (
    "I reached the maximum number of tool-calling steps "
    "for this request. Please try a simpler request."
)


class ConversationService:

    topic_request = re.compile(
        r"(?:(?:do you )?remember|(?:can you )?(?:find|search for|look up)) "
        r"(?:(?:a|the|our|that|my) )?(?:conversation|chat|thread) (?:about|on) (?P<topic>.+)"
        r"|(?:do you )?remember (?:that|the) (?P<item>.+?) (?:that )?i asked you to .+"
    )

    def __init__(self):
        self.ai = OllamaService()
        self.memory = MemoryService()
        self.memory_commands = MemoryCommandService()

        self.tool_executor = create_tool_executor()
        self.ollama_tools = convert_registry_to_ollama_tools(
            self.tool_executor.registry
        )

        self.max_tool_iterations = 5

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

    def _command_reply(self, message: str, session_id: str) -> str | None:
        # Saved-chat lookups also accept phrases that start with "remember".
        answer = self.previous_prompts(message, session_id)
        if answer is not None:
            return answer
        return self.memory_commands.handle_command(message)

    def _model_messages(self, message: str, history: list[dict]) -> list[dict]:
        relevant_memories = self.memory.retrieve_relevant_memories(message, limit=5)
        memory_context = ""

        if relevant_memories:
            memory_items = "\n".join(f"- {memory['content']}" for memory in relevant_memories)
            memory_context = f"""

        RELEVANT LONG-TERM MEMORIES

        The following information was explicitly saved for future
        conversations. Use it when relevant to the user's request.

        {memory_items}

        Do not force memories into unrelated answers.
        """

        return [
            {"role": "system", "content": AIVA_SYSTEM_PROMPT + memory_context},
            *history,
            {"role": "user", "content": message},
        ]

    def _confirmation_required(self, tool_names):
        for tool_name in tool_names:
            tool = self.tool_executor.registry.get(tool_name)
            if tool and tool.requires_confirmation:
                return tool_name
        return None

    @staticmethod
    def _confirmation_reply(tool_name):
        return (
            f"I need your confirmation before running '{tool_name}'. "
            "No tools in this request were executed. "
            "The confirmation interface is not available yet."
        )

    @staticmethod
    def _parse_tool_arguments(arguments):
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                return None
        return arguments if isinstance(arguments, dict) else None

    def _execute_tool(self, tool_name, arguments):
        arguments = self._parse_tool_arguments(arguments)
        if arguments is None:
            return {
                "success": False,
                "tool": tool_name,
                "error": "Tool arguments must be a valid JSON object.",
            }

        return self.tool_executor.execute(tool_name=tool_name, arguments=arguments)

    async def _generate_with_tools(
        self,
        messages: list[dict],
    ) -> str:
        """
        Generate a response while allowing the model to call registered tools.

        Tool calls are executed by the backend, never directly by the model.
        """

        for _ in range(self.max_tool_iterations):

            assistant_message = await self.ai.generate_response_with_tools(
                messages=messages,
                tools=self.ollama_tools,
            )

            tool_calls = assistant_message.get("tool_calls") or []

            # The model has returned an ordinary text response.
            if not tool_calls:
                return assistant_message.get("content", "")

            # Check whether any requested tool requires confirmation.
            # Do this before executing any tool in the batch.
            confirmation = self._confirmation_required(
                call.get("function", {}).get("name") for call in tool_calls
            )
            if confirmation is not None:
                return self._confirmation_reply(confirmation)

            # Preserve the assistant's original tool-call message.
            messages.append(assistant_message)

            # Execute each requested tool.
            for tool_call in tool_calls:

                function = tool_call.get("function", {})
                tool_name = function.get("name")
                arguments = function.get("arguments", {})

                result = self._execute_tool(tool_name, arguments)

                # Return the tool result to Ollama.
                reply = {
                    "role": "tool",
                    "tool_name": tool_name,
                    "content": json.dumps(
                        result,
                        ensure_ascii=False,
                    ),
                }
                if call_id := tool_call.get("id"):
                    reply["tool_call_id"] = call_id
                messages.append(reply)

        return TOOL_ITERATION_LIMIT


    async def chat(self, message: str, session_id: str | None):

        now = datetime.now(timezone.utc).isoformat()
        new_conversation = session_id is None

        if new_conversation:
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

                history = get_messages(connection, session_id)

        try:
            answer = self._command_reply(message, session_id)

            if answer is None:
                messages = self._model_messages(message, history)
                answer = await self._generate_with_tools(messages)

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
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(
                status_code=503,
                detail=f"AIVA could not process the request: {error}"
            ) from error

        with get_db_connection() as connection:

            if new_conversation:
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
                updated = connection.execute(
                    """
                    UPDATE conversations
                    SET updated_at = ?
                    WHERE id = ?
                    """,
                    (now, session_id)
                )
                if not updated.rowcount:
                    raise HTTPException(status_code=404, detail="Conversation not found")

            insert_messages(connection, session_id, [
                {"role": "user", "content": message},
                {"role": "assistant", "content": answer},
            ], now)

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

            messages = get_messages(connection, session_id, include_details=True)

        return {
            "conversation": dict(conversation),
            "messages": messages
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

    def _start_stream_turn(self, message, session_id):
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection() as connection:
            if session_id is None:
                session_id = str(uuid4())
                history = []
                connection.execute(
                    """
                    INSERT INTO conversations (id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (session_id, message[:100], now, now),
                )
            else:
                updated = connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (now, session_id),
                )
                if not updated.rowcount:
                    raise HTTPException(status_code=404, detail="Conversation not found")
                history = get_messages(connection, session_id)

            turn_id = insert_messages(
                connection, session_id, [{"role": "user", "content": message}], now,
            )
        return session_id, turn_id, history

    @staticmethod
    def _save_stream_messages(session_id, turn_id, messages):
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection() as connection:
            updated = connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )
            if updated.rowcount:
                insert_messages(connection, session_id, messages, now, turn_id=turn_id)

    def _stream_tool_requests(self, tool_calls):
        requests = []
        native_calls = []
        for call in tool_calls:
            call = call if isinstance(call, dict) else {}
            function = call.get("function")
            if not isinstance(function, dict):
                function = {}
            name = function.get("name")
            name = name if isinstance(name, str) else ""
            arguments = function.get("arguments", {})
            call_id = call.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = str(uuid4())
            requests.append({
                "tool_call_id": call_id,
                "tool_name": name,
                "arguments": arguments,
            })
            # Keep the provider's call ID and index when sending the request back.
            native_calls.append({"id": call_id, "function": function | {
                "name": name,
                "arguments": self._parse_tool_arguments(arguments) or {},
            }})
        return requests, native_calls

    async def _stream_tool_batch(self, session_id, turn_id, messages, assistant, requests, confirmation):
        messages.append(assistant)
        history = [assistant | {"tool_call_ids": [call["tool_call_id"] for call in requests]}]

        def record_result(call, status, result):
            reply = {
                "role": "tool",
                "tool_name": call["tool_name"],
                "tool_call_id": call["tool_call_id"],
                "content": json.dumps(result, ensure_ascii=False),
            }
            messages.append(reply)
            history.append(reply | {
                "tool_status": status,
                "tool_arguments": call["arguments"],
            })

        try:
            for call in requests:
                yield {"type": "tool_request", **call}

            for call in requests:
                tool_name = call["tool_name"]
                reference = {"tool_call_id": call["tool_call_id"], "tool_name": tool_name}
                if confirmation is not None:
                    status = "confirmation_required" if tool_name == confirmation else "skipped"
                    result = {"success": False, "tool": tool_name, "message": self._confirmation_reply(confirmation)}
                    if status == "confirmation_required":
                        result["requires_confirmation"] = True
                else:
                    yield {"type": "tool_status", **reference, "status": "running"}
                    result = await anyio.to_thread.run_sync(self._execute_tool, tool_name, call["arguments"])
                    status = "completed" if result["success"] else "failed"

                record_result(call, status, result)
                await anyio.lowlevel.checkpoint_if_cancelled()
                yield {"type": "tool_result", **reference, "status": status, "result": result}
        finally:
            # Keep the assistant request and one result per tool together in replay history.
            for call in requests[len(history) - 1:]:
                record_result(call, "interrupted", {
                    "success": False,
                    "tool": call["tool_name"],
                    "error": "The request was interrupted before the tool returned a result.",
                })
            self._save_stream_messages(session_id, turn_id, history)

    async def stream_chat(self, message: str, session_id: str | None):
        session_id, turn_id, history = self._start_stream_turn(message, session_id)
        yield {"type": "session", "session_id": session_id}
        await anyio.lowlevel.checkpoint()

        content = []

        try:
            try:
                answer = self._command_reply(message, session_id)
                if answer is None:
                    messages = self._model_messages(message, history)
                    for _ in range(self.max_tool_iterations):
                        thinking = []
                        tool_calls = []
                        chunks = self.ai.generate_stream_with_tools(messages, self.ollama_tools)
                        try:
                            async for chunk in chunks:
                                tool_calls.extend(chunk.get("tool_calls") or [])
                                if chunk.get("thinking"):
                                    thinking.append(chunk["thinking"])
                                if token := chunk.get("content"):
                                    content.append(token)
                                    yield {"type": "token", "content": token, "session_id": session_id}
                        finally:
                            with anyio.CancelScope(shield=True):
                                await chunks.aclose()

                        assistant = {"role": "assistant", "content": "".join(content)}
                        if not tool_calls:
                            self._save_stream_messages(session_id, turn_id, [assistant])
                            content.clear()
                            break

                        requests, assistant["tool_calls"] = self._stream_tool_requests(tool_calls)
                        if thinking:
                            assistant["thinking"] = "".join(thinking)
                        confirmation = self._confirmation_required(call["tool_name"] for call in requests)
                        content.clear()
                        events = self._stream_tool_batch(session_id, turn_id, messages, assistant, requests, confirmation)
                        try:
                            async for event in events:
                                yield {**event, "session_id": session_id}
                        finally:
                            await events.aclose()
                        if confirmation is not None:
                            answer = self._confirmation_reply(confirmation)
                            break
                    else:
                        answer = TOOL_ITERATION_LIMIT

                if answer is not None:
                    self._save_stream_messages(session_id, turn_id, [{"role": "assistant", "content": answer}])
                    yield {"type": "token", "content": answer, "session_id": session_id}
            finally:
                if content:
                    self._save_stream_messages(session_id, turn_id, [
                        {"role": "assistant", "content": "".join(content), "interrupted": True},
                    ])
        except httpx.TimeoutException:
            error_message = "AIVA's AI service timed out."
        except httpx.RequestError:
            error_message = "AIVA cannot connect to the local AI service."
        except Exception as error:
            error_message = str(error)
        else:
            yield {"type": "done", "session_id": session_id}
            return

        yield {"type": "error", "message": error_message, "session_id": session_id}

