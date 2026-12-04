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


def get_messages(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    include_details: bool = False,
) -> list[dict]:
    rows = connection.execute(
        """
        SELECT id, role, content, created_at, metadata FROM messages
        WHERE conversation_id = ?
        ORDER BY COALESCE(turn_id, id), id
        """,
        (session_id,),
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
        messages.append(message)
    return messages
