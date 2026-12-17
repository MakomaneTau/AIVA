import json
import re
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

import anyio
from fastapi import HTTPException

from app.core.chat_errors import public_chat_error
from app.core.timings import get_timings, measure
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
from app.services.action_context import (
    ACTION, INVALID_CALL, MOVE_SOURCE, batch_problem, can_release, checked_text, resolve_action, search_reply,
)
from app.services.tools.file_system_tools import MovePreparationError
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

    def _local_reply(self, message, session_id, history, boundary):
        answer = self._command_reply(message, session_id, before_message_id=boundary)
        if answer is not None:
            return answer
        if history and (draft := history[-1].get("move_clarification")):
            # Only a path choice can resume this draft. Revalidate every action
            # and issue a new approval before any side effect.
            choice = re.fullmatch(r"""(?:use |choose )?["']?([^"'\n]+?\.\w+)["']?[.!]?""", message.strip(), re.I)
            if choice and Path(choice[1]) in [Path(path) for path in draft["choices"]]:
                selected = Path(choice[1])
                path = str(selected) if selected.parent != Path(".") else f"./{selected}"
                return self._prepare_confirmation(
                    session_id, draft["requests"], draft["prompt"], chosen={draft["index"]: path},
                )
        return resolve_action(message, history, session_id, self.approvals)

    @staticmethod
    def _without_receipts(history):
        # Keep the original user turn paired with a neutral acknowledgement.
        cleaned = []
        for item in history:
            if item.get("approval_request_id"):
                item = item | {"content": "That earlier proposal is handled separately."}
            elif item.get("approval_status"):
                item = item | {"content": f"Earlier decision status was {item['approval_status']}."}
            cleaned.append(item)
        return cleaned

    def _turn_tools(self, message):
        # Avoid repeating an earlier folder request when generating a single new file.
        if (re.search(r"\b(?:create|write|make)\b[^.?!]*\bfile\b", message, re.I)
                and not re.search(r"\b(?:and|then|folder|directory|read|list|search|move|delete|open)\b", message, re.I)):
            return [tool for tool in self.ollama_tools if tool["function"]["name"] == "create_file"]
        return self.ollama_tools

    def _model_messages(self, message: str, session_id: str, history: list[dict]) -> list[dict]:
        system = {"role": "system", "content": AIVA_SYSTEM_PROMPT}
        if ACTION.search(message):
            # Do not teach Ollama to imitate backend approval receipts on new requests.
            history = self._without_receipts(history)
            system["content"] += (
                "\nFor a new action, issue a native tool call. Never write the approval prompt, "
                "tool status or receipt yourself. The backend handles approval and execution. "
                "Choose a descriptive filename when asked to generate an example file."
            )
        if batch_problem(message):
            system["content"] += (
                "\nReturn all requested actions together, one native call per action. "
                "When the user delegates the choice of exercises, choose distinct simple problems, "
                "filenames and complete code yourself. Use move_file for each move."
            )
        current = {"role": "user", "content": message}
        available = input_budget(self._turn_tools(message)) - message_cost(system) - message_cost(current)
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
        return f"Approval required. {approval.prompt()}"

    @staticmethod
    def _approval_message(approval: ToolApproval) -> dict:
        return {
            "role": "assistant",
            "content": ConversationService._approval_reply(approval),
            "approval_request_id": approval.approval_id,
        }

    def _prepare_confirmation(self, session_id: str, requests, prompt: str, *, chosen=None):
        if problem := batch_problem(prompt, requests):
            return problem
        sources = MOVE_SOURCE.findall(prompt)
        clarification = None
        destinations = set()
        approvals = []
        errors = []
        for number, call in enumerate(requests, 1):
            name = call["tool_name"]
            requested = None
            if name == "move_file" and sources:
                parsed = self._parse_tool_arguments(call["arguments"]) or {}
                model_name = Path(str(parsed.get("source", ""))).name
                matches = [src for src in sources if Path(Path(src).name) == Path(model_name)]
                if not matches and len(sources) > 1:
                    return f"No approval prepared for this request: {prompt}\nI couldn't match the move source {model_name}."
                requested = matches[0] if matches else sources[0]
                sources.remove(requested)
            requested = (chosen or {}).get(number, requested)
            try:
                approval = self._prepare_action(session_id, name, call["arguments"], approvals, requested)
            except MovePreparationError as error:
                if error.choices:
                    clarification = {"requests": requests, "index": number, "prompt": prompt, "choices": error.choices}
                args = self._parse_tool_arguments(call["arguments"])
                errors.append(f"Action {number}. Move {requested or args['source']} to {args['destination']}. {error}")
                continue
            if isinstance(approval, str):
                errors.append(f"Action {number}. {approval}")
            else:
                destination = approval.action_details.get("destination")
                if destination and Path(destination) in destinations:
                    errors.append(f"Action {number}. Multiple actions target {destination}. Choose separate paths.")
                    continue
                if destination:
                    destinations.add(Path(destination))
                approvals.append(approval)
        if errors:
            reason = " ".join(errors)
            if len(requests) > 1:
                ready = " ".join(a.prompt() for a in approvals)
                reason = f"No approval prepared for this request: {prompt}\n{reason} Other proposals: {ready}"
            if clarification and len(errors) == 1:
                return {"role": "assistant", "content": reason, "move_clarification": clarification}
            return reason
        return ToolApprovalService.group(approvals)

    def _prepare_action(self, session_id, tool_name, arguments, previous, requested=None):
        parsed = self._parse_tool_arguments(arguments)
        if parsed is None:
            return f"I couldn't prepare '{tool_name}' for approval. Tool arguments must be a valid JSON object."
        target = parsed.get("path") or requested or parsed.get("source") or ""
        label = f"I couldn't prepare '{tool_name}' for {target}."
        try:
            options = {"requested_source": requested} if requested else {}
            approval = self.approvals.prepare(session_id, tool_name, parsed, previous=tuple(previous), **options)
        except MovePreparationError:
            raise
        except (ValueError, OSError, RuntimeError) as error:
            if str(error) in {"The destination already exists.", "Destination directory does not exist.",
                              "This file type is not supported.", "File exceeds the 1 MB size limit."}:
                return f"{label} {error}"
            if tool_name == "move_file":
                missing = [key for key in ("source", "destination") if not isinstance(parsed.get(key), str)]
                if missing:
                    return f"{label} Missing or invalid {' and '.join(missing)}."
            if tool_name == "create_file" and not isinstance(parsed.get("content"), str):
                return f"{label} The proposed file contents are missing."
            return f"{label} Check the workspace path and arguments and try again."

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

        result = self.tool_executor.execute(tool_name=tool_name, arguments=arguments)
        if not result["success"] and "error" in result:
            return {**result, "error": "The tool could not complete the request. Check its arguments and try again."}
        return result

    async def _generate_with_tools(
        self,
        messages: list[dict],
        session_id: str,
    ) -> str | ToolApproval | dict:
        """
        Generate a response while allowing the model to call registered tools.

        Tool calls are executed by the backend, never directly by the model.
        """

        prompt = messages[-1]["content"]
        tools = self._turn_tools(prompt)
        for _ in range(self.max_tool_iterations):
            request_messages = fit_model_request(messages, tools)
            if request_messages is None:
                return CONTEXT_LIMIT_REPLY
            with measure("model"):
                assistant_message = await self.ai.generate_response_with_tools(
                    messages=request_messages,
                    tools=tools,
                )

            tool_calls = assistant_message.get("tool_calls") or []

            # The model has returned an ordinary text response.
            if not tool_calls:
                return checked_text(prompt, assistant_message.get("content"))

            # Check whether any requested tool requires confirmation.
            # Do this before executing any tool in the batch.
            if not self._valid_calls(tool_calls, tools):
                return batch_problem(prompt, reason=INVALID_CALL) or INVALID_CALL
            requests, _ = self._tool_requests(tool_calls)
            protected = self._protected_calls(requests)
            if protected:
                if len(protected) == len(requests):
                    return self._prepare_confirmation(session_id, protected, prompt)
                notice = self._confirmation_reply(protected[0]["tool_name"])
                return batch_problem(prompt, protected, notice) or notice

            # Replay only the calls, without unverified narration.
            messages.append(assistant_message | {"content": ""})

            # Execute each requested tool.
            for tool_call in tool_calls:

                function = tool_call.get("function", {})
                tool_name = function.get("name")
                arguments = function.get("arguments", {})

                result = self._execute_tool(tool_name, arguments)

                if self._standalone_search(prompt, requests):
                    return search_reply(result)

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

        answer = self._local_reply(message, session_id, history, before_message_id)
        if answer is None:
            messages = self._model_messages(message, session_id, history)
            answer = await self._generate_with_tools(messages, session_id)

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
            reply, approval = self._store_reply(connection, answer)
            answer = reply["content"]
            insert_messages(connection, session_id, [reply], now, turn_id=turn_id)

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

    def _store_reply(self, connection, answer):
        if isinstance(answer, dict) and "move_clarification" in answer:
            return answer, None
        if isinstance(answer, ToolApproval):
            approval = self.approvals.save(connection, answer)
            if approval is None:
                return {
                    "role": "assistant",
                    "content": "A different proposal for that target is pending. Please review pending approvals first.",
                }, None
            if approval.status == "pending":
                return self._approval_message(approval), approval
            answer = ("The outcome is unconfirmed. I won't repeat this action."
                      if approval.status == "executing" else "That request is no longer pending. Please check its status.")
        return {"role": "assistant", "content": answer}, None

    def _save_stream_messages(self, session_id, turn_id, messages, *, answer=None):
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection() as connection:
            updated = connection.execute(
                "UPDATE conversations SET updated_at = MAX(updated_at, ?) WHERE id = ?",
                (now, session_id),
            )
            if updated.rowcount:
                if answer is not None:
                    reply, approval = self._store_reply(connection, answer)
                    insert_messages(connection, session_id, [reply], now, turn_id=turn_id)
                    return reply["content"], approval
                insert_messages(connection, session_id, messages, now, turn_id=turn_id)
            elif answer is not None:
                raise HTTPException(status_code=404, detail="Conversation not found")

    @staticmethod
    def _valid_calls(calls, tools):
        allowed = {tool["function"]["name"] for tool in tools}
        return isinstance(calls, list) and all(
            isinstance(call, dict) and isinstance(fn := call.get("function"), dict)
            and isinstance(fn.get("name"), str) and fn["name"].strip() and "arguments" in fn
            and fn["name"] in allowed
            for call in calls
        )

    @staticmethod
    def _standalone_search(prompt, requests):
        return (len(requests) == 1 and requests[0]["tool_name"] == "search_files"
                and not re.search(r"\b(?:create|write|move|delete|edit|read|open|and then)\b", prompt, re.I))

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
        released = 0
        timings = get_timings()

        try:
            try:
                answer = self._local_reply(message, session_id, history, turn_id)
                if answer is None:
                    messages = self._model_messages(message, session_id, history)
                    tools = self._turn_tools(message)
                    for _ in range(self.max_tool_iterations):
                        request_messages = fit_model_request(messages, tools)
                        if request_messages is None:
                            answer = CONTEXT_LIMIT_REPLY
                            break
                        thinking = []
                        tool_calls = []
                        with measure("model"):
                            chunks = self.ai.generate_stream_with_tools(request_messages, tools)
                            try:
                                async for chunk in chunks:
                                    calls = chunk.get("tool_calls") or []
                                    tool_calls.extend(calls if isinstance(calls, list) else [None])
                                    if chunk.get("thinking"):
                                        thinking.append(chunk["thinking"])
                                    if token := chunk.get("content"):
                                        if timings and isinstance(token, str) and token.strip():
                                            timings.mark_model_text()
                                        if not isinstance(token, str):
                                            raise ValueError("Invalid model text")
                                        content.append(token)
                                        if not tool_calls and can_release(message, "".join(content)):
                                            while released < len(content):
                                                released += 1
                                                yield {"type": "token", "content": content[released - 1], "session_id": session_id}
                            finally:
                                with anyio.CancelScope(shield=True):
                                    await chunks.aclose()

                        # Discard buffered prose when a protected call arrives.
                        remaining, released = content[released:], 0
                        tokens, content = content, []
                        raw = "".join(tokens)
                        safe = checked_text(message, raw)
                        if not tool_calls:
                            assistant = {"role": "assistant", "content": safe}
                            self._save_stream_messages(session_id, turn_id, [assistant])
                            for token in (remaining if raw == safe else [safe]):
                                yield {"type": "token", "content": token, "session_id": session_id}
                            break
                        if not self._valid_calls(tool_calls, tools):
                            answer = batch_problem(message, reason=INVALID_CALL) or INVALID_CALL
                            break
                        assistant = {"role": "assistant", "content": ""}
                        requests, assistant["tool_calls"] = self._tool_requests(tool_calls)
                        if thinking:
                            assistant["thinking"] = "".join(thinking)
                        protected = self._protected_calls(requests)
                        confirmation = protected[0]["tool_name"] if protected else None
                        if protected and len(protected) == len(requests):
                            answer = self._prepare_confirmation(session_id, protected, message)
                            break
                        if not protected and raw == safe and not self._standalone_search(message, requests):
                            assistant["content"] = safe
                            for token in remaining:
                                yield {"type": "token", "content": token, "session_id": session_id}

                        events = self._stream_tool_batch(session_id, turn_id, messages, assistant, requests, confirmation)
                        try:
                            async for event in events:
                                if event["type"] == "tool_result" and self._standalone_search(message, requests):
                                    answer = search_reply(event["result"])
                                yield {**event, "session_id": session_id}
                        finally:
                            await events.aclose()
                        if answer is not None:
                            break
                        if confirmation is not None:
                            notice = self._confirmation_reply(confirmation)
                            answer = batch_problem(message, protected, notice) or notice
                            break
                    else:
                        answer = TOOL_ITERATION_LIMIT

                if answer is not None:
                    text, approval = self._save_stream_messages(session_id, turn_id, [], answer=answer)
                    if approval:
                        yield {"type": "tool.approval_required", **approval.model_dump(mode="json")}
                    else:
                        yield {"type": "token", "content": text, "session_id": session_id}
            except BaseException as exc:
                partial = "".join(content)
                if partial and checked_text(message, partial) == partial:
                    self._save_stream_messages(session_id, turn_id, [
                        {"role": "assistant", "content": partial, "interrupted": True},
                    ])
                    if isinstance(exc, Exception) and released < len(content):
                        yield {"type": "token", "content": "".join(content[released:]), "session_id": session_id}
                raise
        except Exception as error:
            _, error_message = public_chat_error(error)
        else:
            yield {"type": "done", "session_id": session_id}
            return

        yield {"type": "error", "message": error_message, "session_id": session_id}

