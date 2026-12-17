import json
import sqlite3
from contextlib import contextmanager

from app.core.config import DATABASE_PATH


MODEL_MESSAGE_FIELDS = ("tool_calls", "tool_name", "tool_call_id", "thinking", "images")


@contextmanager
def get_db_connection():
    connection = sqlite3.connect(DATABASE_PATH)

    connection.row_factory = sqlite3.Row

    try:
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def initialize_database():
    with get_db_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                metadata TEXT,
                turn_id INTEGER,

                FOREIGN KEY (conversation_id)
                REFERENCES conversations(id)
            )
        """)

        columns = {row["name"] for row in connection.execute("PRAGMA table_info(messages)")}
        if "metadata" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN metadata TEXT")
        if "turn_id" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN turn_id INTEGER")

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_messages_conversation
            ON messages(conversation_id)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS tool_approvals (
                approval_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES conversations(id),
                tool_name TEXT NOT NULL,
                arguments TEXT NOT NULL,
                action_details TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('pending', 'executing', 'succeeded', 'failed', 'rejected', 'expired')
                ),
                decision TEXT CHECK (decision IN ('approve', 'reject')),
                decided_at TEXT,
                result TEXT
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_tool_approvals_session
            ON tool_approvals(session_id)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_memories_category
            ON memories(category)
        """)


def insert_messages(
    connection: sqlite3.Connection,
    session_id: str,
    messages: list[dict],
    created_at: str,
    *,
    turn_id: int | None = None,
) -> int | None:
    """Insert messages in the current transaction and return the last row ID."""
    cursor = connection.cursor()
    for message in messages:
        metadata = {
            key: value for key, value in message.items() if key not in {"role", "content"}
        }
        cursor.execute(
            """
            INSERT INTO messages (conversation_id, role, content, created_at, metadata, turn_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                message["role"],
                message.get("content", ""),
                created_at,
                json.dumps(metadata, ensure_ascii=False) if metadata else None,
                turn_id,
            ),
        )
    return cursor.lastrowid


def next_message_boundary(connection: sqlite3.Connection) -> int:
    """Return an exclusive ID boundary for the history visible to this request."""
    return connection.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM messages").fetchone()[0]


def get_messages(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    include_details: bool = False,
    include_ids: bool = False,
    recent_turns: int | None = None,
) -> list[dict]:
    rows = connection.execute(
        """
        SELECT id, role, content, created_at, metadata FROM messages
        WHERE conversation_id = :session_id
          AND COALESCE(turn_id, id) >= CASE WHEN :recent_turns IS NULL THEN 0 ELSE COALESCE((
            SELECT MIN(id) FROM (
                SELECT id FROM messages WHERE conversation_id = :session_id AND role = 'user'
                ORDER BY id DESC LIMIT :recent_turns
            )
          ), 0) END
        ORDER BY COALESCE(turn_id, id), id
        """,
        {"session_id": session_id, "recent_turns": recent_turns},
    )

    messages = []
    for row in rows:
        metadata = json.loads(row["metadata"]) if row["metadata"] else {}
        if not include_details and row["role"] == "assistant" and metadata.get("interrupted"):
            continue
        message = {"role": row["role"], "content": row["content"]}
        if include_details:
            message.update({key: value for key, value in metadata.items() if key != "thinking"})
            message.update(id=row["id"], created_at=row["created_at"])
        else:
            message.update({key: metadata[key] for key in MODEL_MESSAGE_FIELDS if key in metadata})
            if include_ids:
                message["id"] = row["id"]
                for key in ("approval_request_id", "approval_status", "move_clarification"):
                    if key in metadata:
                        message[key] = metadata[key]
        messages.append(message)
    return messages
