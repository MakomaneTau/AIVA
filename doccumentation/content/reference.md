## Project and runtime entry points

Paths link to the exact Milestone 1 snapshot. Binary assets are described here and remain in the source repository.

| File | Purpose |
| --- | --- |
| {{file:.gitignore}} | Ignores the root workspace and pytest cache. |
| {{file:.vscode/settings.json}} | Enables Python environment-file loading in the VS Code terminal. |
| {{file:README.md}} | States the hybrid, local-first assistant project goal. |
| {{file:backend/.gitignore}} | Ignores the venv, Python caches, `.env`, database, workspace and local voice artifacts. |
| {{file:backend/package.json}} | Wraps development server, Windows testing and voice CLI commands in npm scripts. |
| {{file:backend/requirements.txt}} | Lists Python API, tool, inference, audio and test dependencies. |
| {{file:backend/voice_assistant.py}} | Main voice client with session recovery, SSE handling, approval UX and playback control. |
| {{file:backend/test_voice.py}} | Standalone five-second recording and Whisper transcription check. |
| {{file:backend/test_tts.py}} | Standalone Piper synthesis and playback check. |
| {{file:backend/aiva_test.wav}} | Tracked WAV sample. The application does not read it as part of the normal voice loop. |
| {{file:backend/en_GB-southern_english_female-low.onnx}} | Tracked ONNX model for the default Piper voice. |
| {{file:backend/en_GB-southern_english_female-low.onnx.json}} | Piper voice configuration for the tracked ONNX model. |

## API, data and orchestration

| File | Purpose |
| --- | --- |
| {{file:backend/app/__init__.py}} | Marks the backend application package. |
| {{file:backend/app/main.py}} | Creates FastAPI, mounts the router and initialises SQLite on startup. |
| {{file:backend/app/api/routes.py}} | Exposes API routes and handles SSE transport, including stream cleanup on disconnect. |
| {{file:backend/app/core/config.py}} | Loads environment variables and derives model, database and context settings. |
| {{file:backend/app/core/system_prompt.py}} | Sets assistant identity, memory cues and model-facing tool behavior. |
| {{file:backend/app/database/connection.py}} | Manages SQLite transactions, initial schema, legacy columns and message encoding. |
| {{file:backend/app/schemas/approval.py}} | Defines action details, allowed decisions, approval states and grouped actions. |
| {{file:backend/app/schemas/chat.py}} | Defines request validation and JSON chat response fields. |
| {{file:backend/app/schemas/memory.py}} | Defines memory create and update inputs. |
| {{file:backend/app/services/conversation.py}} | Coordinates chat, context, Ollama, tool loops, approvals, history and SSE events. |
| {{file:backend/app/services/conversation_history.py}} | Implements conversation commands, topic search, resumption and excerpt selection. |
| {{file:backend/app/services/retrieval.py}} | Normalizes useful search terms for memory and history relevance. |
| {{file:backend/app/services/ai/context_window.py}} | Estimates context cost and fits recent turns, tool results and references within the model budget. |
| {{file:backend/app/services/ai/ollama.py}} | Adapts JSON and incremental Ollama `/api/chat` messages. |
| {{file:backend/app/services/ai/tool_schema.py}} | Converts registry metadata into native Ollama function schemas. |
| {{file:backend/app/services/memory/__init__.py}} | Marks the memory package. |
| {{file:backend/app/services/memory/memory_commands.py}} | Recognizes explicit save, list and forget phrases without a model round trip. |
| {{file:backend/app/services/memory/memory_service.py}} | Stores, ranks, updates and removes explicit memories. |

## Tool and voice services

| File | Purpose |
| --- | --- |
| {{file:backend/app/services/tools/__init__.py}} | Exposes the base tool, registry and executor imports. |
| {{file:backend/app/services/tools/base.py}} | Defines the contract for metadata, optional approval details and execution. |
| {{file:backend/app/services/tools/registry.py}} | Registers named tools and supplies independent schema copies. |
| {{file:backend/app/services/tools/validator.py}} | Validates tool input against JSON Schema Draft 2020-12. |
| {{file:backend/app/services/tools/executor.py}} | Resolves tools, validates inputs, enforces confirmation and returns structured successes or failures. |
| {{file:backend/app/services/tools/tool_setup.py}} | Registers the twelve built-in tools. |
| {{file:backend/app/services/tools/system_tools.py}} | Implements local date and time, system information and battery status. |
| {{file:backend/app/services/tools/application_tools.py}} | Resolves allow-listed Windows applications and launches approved requests. |
| {{file:backend/app/services/tools/file_system_tools.py}} | Handles scoped paths, file reads and approved workspace changes. |
| {{file:backend/app/services/tools/approvals.py}} | Persists, expires, groups, claims and executes approval records. |
| {{file:backend/app/services/voice/__init__.py}} | Marks the voice service package. |
| {{file:backend/app/services/voice/speech_to_text.py}} | Buffers microphone audio and transcribes it with Faster Whisper. |
| {{file:backend/app/services/voice/voice_activity.py}} | Uses Silero VAD to identify when an utterance starts and ends. |
| {{file:backend/app/services/voice/text_to_speech.py}} | Cleans speech text, runs Piper and plays audio with a cancellable output stream. |

## Automated tests

| File | Purpose |
| --- | --- |
| {{file:backend/tests/test_api.py}} | Covers HTTP root, health, request validation and chat response wiring. |
| {{file:backend/tests/test_application_tools.py}} | Checks Windows app lookup, allow-list and launcher behavior with substitutes. |
| {{file:backend/tests/test_conversation_context.py}} | Exercises context budgets, recent turns and relevant past excerpts. |
| {{file:backend/tests/test_conversation_tools.py}} | Checks orchestration for tool calls and follow-up model replies. |
| {{file:backend/tests/test_file_system_tools.py}} | Covers scoped path resolution and file tool behavior in temporary workspaces. |
| {{file:backend/tests/test_memory_commands.py}} | Covers explicit save, list and forget behavior, including ambiguity. |
| {{file:backend/tests/test_memory_retrieval.py}} | Checks lexical relevance, ranking and follow-up context for memories. |
| {{file:backend/tests/test_message_history.py}} | Checks metadata persistence and saved message handling. |
| {{file:backend/tests/test_ollama_tools.py}} | Checks Ollama tool payloads, response fragments and error behavior. |
| {{file:backend/tests/test_previous_prompts.py}} | Covers previous prompts, conversation title reading and topic recall. |
| {{file:backend/tests/test_system_tools.py}} | Checks time, host information and battery response shapes. |
| {{file:backend/tests/test_tool_schema.py}} | Checks native function schema conversion and isolation. |
| {{file:backend/tests/test_tool_setup.py}} | Checks built-in registration and executor setup. |
| {{file:backend/tests/test_tool_validator.py}} | Checks JSON Schema input validation and error cases. |
| {{file:backend/tests/test_tools.py}} | Covers base registry and executor behavior, including confirmation gates. |
| {{file:backend/tests/test_voice_activity.py}} | Checks speech segmentation and voice input behavior with substituted audio/model components. |
| {{file:backend/tests/test_voice_conversations.py}} | Covers persisted sessions and voice conversation behavior. |
| {{file:backend/tests/test_voice_playback.py}} | Exercises CLI playback interruption and audio error handling. |

## Conversation and tools integration tests

| File | Purpose |
| --- | --- |
| {{file:backend/tests/conversation_tools_e2e/__init__.py}} | Marks the integration test package. |
| {{file:backend/tests/conversation_tools_e2e/conftest.py}} | Provides isolated database setup, API client, and model fixtures. |
| {{file:backend/tests/conversation_tools_e2e/helpers.py}} | Provides test helpers for creating simulated replies and tool calls. |
| {{file:backend/tests/conversation_tools_e2e/test_approval_workflows.py}} | Covers batch actions, deferred decisions and recorded outcomes. |
| {{file:backend/tests/conversation_tools_e2e/test_confirmation.py}} | Covers protected tool requests, rejection, expiry and the decision flow. |
| {{file:backend/tests/conversation_tools_e2e/test_iteration_limit.py}} | Checks the bounded tool/model loop. |
| {{file:backend/tests/conversation_tools_e2e/test_json_string_arguments.py}} | Checks valid JSON-string tool arguments. |
| {{file:backend/tests/conversation_tools_e2e/test_malformed_arguments.py}} | Checks failure handling for malformed tool arguments. |
| {{file:backend/tests/conversation_tools_e2e/test_normal_response.py}} | Checks an ordinary chat reply with no tools. |
| {{file:backend/tests/conversation_tools_e2e/test_streaming.py}} | Checks SSE sequencing, streamed tools, errors and persistence. |
| {{file:backend/tests/conversation_tools_e2e/test_tool_execution.py}} | Checks execution and the tool result passed back to the model. |
