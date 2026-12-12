## The request path

<div class="flow" aria-label="Voice request flow"><ol><li><strong>Voice CLI</strong><span>Capture speech and transcribe it locally</span></li><li><strong>FastAPI</strong><span>Validate the request and open the chat stream</span></li><li><strong>Conversation service</strong><span>Load history and memory, choose the next step</span></li><li><strong>Ollama and tools</strong><span>Generate text or request a registered action</span></li><li><strong>Voice CLI and Piper</strong><span>Render events, settle approvals, and play speech</span></li></ol></div>

The CLI owns microphone input and speaker output. It sends transcribed text with an optional `session_id`. FastAPI validates the request with Pydantic and forwards it to `ConversationService`. The orchestrator handles recognized memory or history commands itself, or builds a request for Ollama. SQLite keeps the state needed across launches. [Voice CLI]({{src:backend/voice_assistant.py}}) · [Conversation service]({{src:backend/app/services/conversation.py}}) · [Database]({{src:backend/app/database/connection.py}}).

## Why these boundaries exist

| Boundary | Design reason |
| --- | --- |
| CLI and HTTP contracts | The application can evolve from a voice CLI to desktop and mobile clients using the same backend behavior. |
| Conversation service and Ollama adapter | AIVA owns history, memory, tool decisions, and persistence. The adapter owns payload and streaming details for the configured model. |
| Model and tool executor | Ollama proposes structured function calls. Registered backend code validates arguments and applies the confirmation rule. |
| SQLite and active-session pointer | SQLite keeps conversations, messages, memories and approvals. The small CLI-side JSON file stores the current chat ID for recovery. |
| SSE and speech playback | Text and tools are visible as events while the request runs. Piper speaks after the CLI completes a chat stream, or during a separate approval prompt. |

## Three paths through chat

1. **Recognized local command.** Session-resume requests can return a different chat ID. History and explicit memory commands can answer directly from stored data without waiting for model inference.
2. **Regular reply or read-only tools.** The backend sends the system prompt, scoped context, user message, and tool schemas to Ollama. If the model requests read-only tools, the backend returns their structured results to Ollama within a five-iteration model loop.
3. **Approval required.** The backend creates a persisted approval and ends the chat’s action path. The client obtains a separate explicit decision. Only the decision route can run a protected action, and the result is written back to the original turn.

The JSON and streaming endpoints use the same core services. JSON retains the user turn and final reply or approval. The streaming path additionally persists tool-call/result pairs for replay and can preserve a partial assistant reply with interruption metadata. The server closes the upstream generator when the HTTP connection ends. [JSON and stream behavior]({{src:backend/app/services/conversation.py}}) · [Disconnect handling]({{src:backend/app/api/routes.py}}).

## Local state and transport

`127.0.0.1:8000` serves the API and `localhost:11434` is the default Ollama address. The backend reads native Ollama JSON-line streaming responses and repackages them as Server-Sent Events. SSE is a one-way stream on the chat request. Approvals, history and memory use separate HTTP routes. The design document proposed WebSockets for future clients. [Ollama adapter]({{src:backend/app/services/ai/ollama.py}}) · [API reference](api.html).

The local API currently has no client authentication. SQLite and the active-session file are stored on disk as ordinary local data. Keep this milestone on loopback. The published docs are static and contain no runtime database or audio files.
