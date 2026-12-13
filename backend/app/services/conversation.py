import json
from datetime import datetime, timezone
from uuid import uuid4

import anyio
import httpx
from fastapi import HTTPException

from app.core.config import OLLAMA_MODEL
from app.core.system_prompt import AIVA_SYSTEM_PROMPT
from app.database.connection import get_db_connection, get_messages, insert_messages, next_message_boundary
from app.schemas.approval import ToolApproval
from app.services.ai.context_window import (
    CONTEXT_LIMIT_REPLY,
    RECENT_TURNS,
    fit_model_request,
    input_budget,
    message_cost,
    model_message,
    reference_context,
    select_recent_history,
)
from app.services.ai.ollama import OllamaService
from app.services.ai.tool_schema import convert_registry_to_ollama_tools
from app.services.conversation_history import ConversationHistory
from app.services.memory.memory_commands import MemoryCommandService
from app.services.memory.memory_service import MemoryService
from app.services.tools.approvals import ToolApprovalService
from app.services.tools.tool_setup import create_tool_executor


TOOL_ITERATION_LIMIT = (
    "I reached the maximum number of tool-calling steps "
    "for this request. Please try a simpler request."
)


class ConversationService:

    def __init__(self):
        self.ai = OllamaService()
        self.history = ConversationHistory()
        self.memory = MemoryService()
        self.memory_commands = MemoryCommandService()

        self.tool_executor = create_tool_executor()
        self.approvals = ToolApprovalService(self.tool_executor)
        self.ollama_tools = convert_registry_to_ollama_tools(
            self.tool_executor.registry
        )

        self.max_tool_iterations = 5

    def _command_reply(self, message: str, session_id: str, *, before_message_id: int) -> str | None:
        # Saved-chat lookups also accept phrases that start with "remember".
        answer = self.history.previous_prompts(message, session_id, before_message_id=before_message_id)
        if answer is not None:
            return answer
        return self.memory_commands.handle_command(message)

    def _model_messages(self, message: str, session_id: str, history: list[dict]) -> list[dict]:
        system = {"role": "system", "content": AIVA_SYSTEM_PROMPT}
        current = {"role": "user", "content": message}
        available = input_budget(self.ollama_tools) - message_cost(system) - message_cost(current)
        reference_budget = min(1200, max(0, available // 4))
        recent = select_recent_history(history, available - reference_budget)
        if reference_budget >= 100:
            memories = self.memory.retrieve_relevant_memories(message, context=history)
            cutoff = recent[0]["id"] if recent else None
            if cutoff is None and history:
                cutoff = history[-1]["id"] + 1
            turns = self.history.retrieve_relevant_turns(message, session_id, before_message_id=cutoff)
            references = reference_context(memories, turns, session_id, reference_budget)
            if references:
                system["content"] += references
            else:
                recent = select_recent_history(history, available)

        return [system, *(model_message(item) for item in recent), current]

    def _continuation_reply(self, message: str, session_id: str | None) -> tuple[str | None, str] | None:
        continuation = self.history.resolve_continuation(message, session_id)
        if continuation is None:
            return None
        target, response = continuation
        return target or session_id, response

    @staticmethod
    def _chat_result(session_id: str | None, answer: str) -> dict:
        return {"session_id": session_id, "response": answer, "provider": "ollama", "model": OLLAMA_MODEL}

    def _protected_calls(self, requests):
        protected = []
        for call in requests:
            tool = self.tool_executor.registry.get(call["tool_name"])
            if tool and tool.requires_confirmation:
                protected.append(call)
        return protected

    @staticmethod
    def _confirmation_reply(tool_name):
        return (
            f"I need your confirmation before running '{tool_name}'. "
            "Please request protected actions separately from other tools."
        )

    @staticmethod
    def _approval_reply(approval: ToolApproval) -> str:
        return f"Approval required. {approval.action_details['prompt']}"

    @staticmethod
    def _approval_message(approval: ToolApproval) -> dict:
        return {
            "role": "assistant",
            "content": ConversationService._approval_reply(approval),
            "approval_request_id": approval.approval_id,
        }

    def _prepare_confirmation(self, session_id: str, requests) -> str | ToolApproval:
        approvals = []
        for call in requests:
            approval = self._prepare_action(session_id, call["tool_name"], call["arguments"], approvals)
            if isinstance(approval, str):
                return approval
            approvals.append(approval)
        return ToolApprovalService.group(approvals)

    def _prepare_action(self, session_id: str, tool_name: str, arguments, previous) -> str | ToolApproval:
        try:
            parsed = self._parse_tool_arguments(arguments)
            if parsed is None:
                raise ValueError("Tool arguments must be a valid JSON object.")
            approval = self.approvals.prepare(session_id, tool_name, parsed, previous=tuple(previous))
        except (ValueError, OSError, RuntimeError) as error:
            return f"I couldn't prepare '{tool_name}' for approval. {error}"

        if approval is None:
            return f"Confirmation is required for '{tool_name}', which currently has no approval prompt."
        return approval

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
        session_id: str,
    ) -> str | ToolApproval:
        """
        Generate a response while allowing the model to call registered tools.

        Tool calls are executed by the backend, never directly by the model.
        """

        for _ in range(self.max_tool_iterations):
            request_messages = fit_model_request(messages, self.ollama_tools)
            if request_messages is None:
                return CONTEXT_LIMIT_REPLY
            assistant_message = await self.ai.generate_response_with_tools(
                messages=request_messages,
                tools=self.ollama_tools,
            )

            tool_calls = assistant_message.get("tool_calls") or []

            # The model has returned an ordinary text response.
            if not tool_calls:
                return assistant_message.get("content", "")

            # Check whether any requested tool requires confirmation.
            # Do this before executing any tool in the batch.
            requests, _ = self._tool_requests(tool_calls)
            protected = self._protected_calls(requests)
            if protected:
                if len(protected) == len(requests):
                    return self._prepare_confirmation(session_id, protected)
                return self._confirmation_reply(protected[0]["tool_name"])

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
        if continuation := self._continuation_reply(message, session_id):
            return self._chat_result(*continuation)
        new_conversation = session_id is None

        with get_db_connection() as connection:
            if new_conversation:
                session_id = str(uuid4())
                history = []

            else:
                conversation = connection.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (session_id,)
                ).fetchone()

                if conversation is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Conversation not found"
                    )

                self.approvals.expire_pending(connection, session_id)
                history = get_messages(connection, session_id, include_ids=True, recent_turns=RECENT_TURNS)
            before_message_id = next_message_boundary(connection)

        approval = None
        try:
            answer = self._command_reply(message, session_id, before_message_id=before_message_id)

            if answer is None:
                messages = self._model_messages(message, session_id, history)
                result = await self._generate_with_tools(messages, session_id)
                if isinstance(result, ToolApproval):
                    approval = result
                    answer = self._approval_reply(approval)
                else:
                    answer = result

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
            now = datetime.now(timezone.utc).isoformat()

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
                    SET updated_at = MAX(updated_at, ?)
                    WHERE id = ?
                    """,
                    (now, session_id)
                )
                if not updated.rowcount:
                    raise HTTPException(status_code=404, detail="Conversation not found")

            turn_id = insert_messages(connection, session_id, [{"role": "user", "content": message}], now)
            reply = self._approval_message(approval) if approval else {"role": "assistant", "content": answer}
            insert_messages(connection, session_id, [reply], now, turn_id=turn_id)
            if approval is not None:
                self.approvals.save(connection, approval)

        response = self._chat_result(session_id, answer)
        if approval is not None:
            response["approval"] = approval.model_dump(mode="json")
        return response


    def list_conversations(self):
        return self.history.list_conversations()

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

            self.approvals.expire_pending(connection, session_id)
            messages = get_messages(connection, session_id, include_details=True)

        return {
            "conversation": dict(conversation),
            "messages": messages
        }


    def delete_conversation(self, session_id: str):

        with get_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")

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
                "DELETE FROM tool_approvals WHERE session_id = ?",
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
                    "UPDATE conversations SET updated_at = MAX(updated_at, ?) WHERE id = ?",
                    (now, session_id),
                )
                if not updated.rowcount:
                    raise HTTPException(status_code=404, detail="Conversation not found")
                self.approvals.expire_pending(connection, session_id)
                history = get_messages(connection, session_id, include_ids=True, recent_turns=RECENT_TURNS)

            turn_id = insert_messages(
                connection, session_id, [{"role": "user", "content": message}], now,
            )
        return session_id, turn_id, history

    def _save_stream_messages(self, session_id, turn_id, messages, *, approval=None):
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection() as connection:
            updated = connection.execute(
                "UPDATE conversations SET updated_at = MAX(updated_at, ?) WHERE id = ?",
                (now, session_id),
            )
            if updated.rowcount:
                insert_messages(connection, session_id, messages, now, turn_id=turn_id)
                if approval is not None:
                    self.approvals.save(connection, approval)
            elif approval is not None:
                raise HTTPException(status_code=404, detail="Conversation not found")

    def _tool_requests(self, tool_calls):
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
        if continuation := self._continuation_reply(message, session_id):
            session_id, answer = continuation
            yield {"type": "session", "session_id": session_id}
            yield {"type": "token", "content": answer, "session_id": session_id}
            yield {"type": "done", "session_id": session_id}
            return

        session_id, turn_id, history = self._start_stream_turn(message, session_id)
        yield {"type": "session", "session_id": session_id}
        await anyio.lowlevel.checkpoint()

        content = []

        try:
            try:
                answer = self._command_reply(message, session_id, before_message_id=turn_id)
                if answer is None:
                    messages = self._model_messages(message, session_id, history)
                    for _ in range(self.max_tool_iterations):
                        request_messages = fit_model_request(messages, self.ollama_tools)
                        if request_messages is None:
                            answer = CONTEXT_LIMIT_REPLY
                            break
                        thinking = []
                        tool_calls = []
                        chunks = self.ai.generate_stream_with_tools(request_messages, self.ollama_tools)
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

                        requests, assistant["tool_calls"] = self._tool_requests(tool_calls)
                        if thinking:
                            assistant["thinking"] = "".join(thinking)
                        protected = self._protected_calls(requests)
                        confirmation = protected[0]["tool_name"] if protected else None
                        content.clear()
                        if protected and len(protected) == len(requests):
                            result = self._prepare_confirmation(session_id, protected)
                            if isinstance(result, ToolApproval):
                                self._save_stream_messages(
                                    session_id, turn_id, [self._approval_message(result)], approval=result,
                                )
                                yield {"type": "tool.approval_required", **result.model_dump(mode="json")}
                            else:
                                answer = result
                            break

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

