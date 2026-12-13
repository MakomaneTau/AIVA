## HTTP routes

The local API base is `http://127.0.0.1:8000`. Open `/docs` or `/openapi.json` on the running backend for the interactive or machine-readable contract. [FastAPI routes]({{src:backend/app/api/routes.py}}).

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Welcome response and API process status. |
| `GET` | `/health` | Reports API process health. |
| `POST` | `/api/chat` | Accepts a chat turn and returns a JSON result with an optional approval. |
| `POST` | `/api/chat/stream` | Accepts the same request and streams SSE frames. |
| `GET` | `/api/conversations` | Lists sessions ordered by last update. |
| `GET` | `/api/conversations/{session_id}` | Returns a `conversation` object and ordered `messages`. |
| `DELETE` | `/api/conversations/{session_id}` | Deletes one conversation and its message and approval records. |
| `GET` | `/api/conversations/{session_id}/approvals/pending` | Lists current pending approvals for a conversation. |
| `POST` | `/api/conversations/{session_id}/approvals/{approval_id}/decision` | Accepts `{"decision":"approve"}` or `{"decision":"reject"}` and returns the recorded approval object. |
| `POST` | `/api/memories` | Saves a memory from `content` and optional `category`. |
| `GET` | `/api/memories` | Lists memories by last update. |
| `PUT` | `/api/memories/{memory_id}` | Replaces the content and category of one memory. |
| `DELETE` | `/api/memories/{memory_id}` | Deletes one saved memory by ID. |

## JSON chat

`message` accepts 1 to 10,000 characters. A normal new turn starts with `session_id: null` or an omitted field. Subsequent turns pass the returned session ID. Memory API inputs accept 1 to 2,000 characters for `content` and up to 50 for `category`, which defaults to `general`. The service rejects blank trimmed content. [Chat schema]({{src:backend/app/schemas/chat.py}}) · [Memory schema]({{src:backend/app/schemas/memory.py}}).

```json
{
  "message": "What time is it?",
  "session_id": null
}
```

An illustrative ordinary response follows. A protected request includes an `approval` object carrying fields such as `approval_id`, `session_id`, `tool_name`, `arguments`, `action_details`, `created_at`, `expires_at`, `status`, `decision`, `decided_at`, and `result`. A `batch` approval places the ordered actions under `arguments.actions`. [Approval schema]({{src:backend/app/schemas/approval.py}}).

```json
{
  "session_id": "example-session-id",
  "response": "It is 16:30 on your computer.",
  "provider": "ollama",
  "model": "gemma4:e2b"
}
```

## Server-Sent Events

The response content type is `text/event-stream`. Each event is a JSON object in a `data:` frame followed by a blank line. Because chat streaming uses `POST` with a JSON body, use a streaming HTTP request with an SSE parser. Browser `EventSource` performs a `GET` and cannot submit this chat body.

| `type` | Fields and meaning |
| --- | --- |
| `session` | `session_id` identifies the active conversation. It may be null in a continuation edge case without an active chat. |
| `token` | `content` is incremental assistant text. |
| `tool_request` | `tool_call_id`, `tool_name`, and `arguments` announce a tool call on the regular or mixed-tool stream path. |
| `tool_status` | Correlated tool state, emitted as `running` for an executing read-only tool. |
| `tool_result` | Correlated `status` and structured `result`. Status can be `completed`, `failed`, `confirmation_required`, or `skipped`. |
| `tool.approval_required` | A pending approval object. Ask for a decision separately after the stream completes. |
| `done` | Successful end of stream. |
| `error` | Terminal failure with `message` after the stream has started. |

An unknown conversation ID on a normal chat turn is rejected with HTTP `404`. Request-schema validation errors are HTTP `422`. A JSON chat returns `504` on an Ollama timeout and `503` on connection or provider-processing errors. After SSE headers are sent, processing failures arrive as `error` events. A client should handle an early HTTP error and an in-stream error independently. [Streaming implementation]({{src:backend/app/services/conversation.py}}).
