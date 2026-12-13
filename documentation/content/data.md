## What gets stored

| Store | Contents and use |
| --- | --- |
| `conversations` | Session ID, first-prompt title up to 100 characters, creation time, and last update. |
| `messages` | Ordered user, assistant and tool records. JSON metadata can carry tool call IDs, status, or interruption state. `turn_id` groups replies and later approval outcomes with their original user turn. |
| `memories` | Content, category, and UTC timestamps. A memory is a separate record you can list, replace, or remove. |
| `tool_approvals` | Session-scoped approval IDs, arguments, displayed details, timestamps, state, decision and structured result. |
| `backend/active_session.json` | CLI-side pointer to the selected session ID. Content still lives in SQLite. |

FastAPI creates missing tables and indexes on startup. It adds missing `metadata` and `turn_id` columns to legacy message tables. Connection helpers commit on success, roll back on exceptions, and close the connection after use. Conversation deletion removes its message and approval records in the same database transaction. Memories remain independently managed. [Database schema]({{src:backend/app/database/connection.py}}) · [Conversation deletion]({{src:backend/app/services/conversation.py}}).

## History, memory and context

**Conversation history** records what happened in a chat. Recent turns are loaded from SQLite and selected as a suffix of intact turns where possible so the model gets coherent context. **Explicit memory** stores facts or preferences supplied by the user. Memory commands run deterministically, and a `forget` command deletes a single exact or partial match. Multiple matches ask the user to be more specific.

Relevant memories are ranked by matching terms, content and category overlap, and recency. Follow-up phrases can use the recent topic. History recall uses lexical matching across saved chats and can inject short excerpts from older turns. References are bounded, labeled by source, and passed as quoted data. There is no vector database in this version. [Memory ranking]({{src:backend/app/services/memory/memory_service.py}}) · [Search terms]({{src:backend/app/services/retrieval.py}}) · [Saved chat retrieval]({{src:backend/app/services/conversation_history.py}}).

## What the model sees

The conversation layer starts from up to 24 recent user turns and estimates the input budget using UTF-8 byte lengths. It reserves response space, template padding and tool schema cost. The remaining space is shared between recent history and relevant references. When fitting an oversized request, it prioritises the current user prompt, keeps the latest tool-call/result pairing, and can shorten long excerpts. If the minimum request cannot fit, AIVA asks for a shorter request instead of forwarding it. Trimming changes what is sent to the model while the saved history remains available through the API.

The streaming path saves interrupted text for conversation detail, where it can be inspected. Interrupted assistant replies are omitted from model replay. The conversation detail also filters `thinking` from returned metadata. [Context fitting]({{src:backend/app/services/ai/context_window.py}}) · [Message encoding and replay]({{src:backend/app/database/connection.py}}).
