from app.database import connection


def test_message_history_migrates_and_keeps_tool_turns_together(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "history.db"))
    session_id = "legacy-session"
    now = "2026-01-01T00:00:00+00:00"
    with connection.get_db_connection() as database:
        database.execute("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        database.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, "user", "Legacy prompt", now),
        )

    connection.initialize_database()
    connection.initialize_database()

    first_prompt = {"role": "user", "content": "List my workspace"}
    other_prompt = {"role": "user", "content": "Another prompt"}
    tool_request = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "request-1", "function": {"name": "list_directory", "arguments": {}}}],
    }
    tool_result = {
        "role": "tool",
        "content": '{"success": true}',
        "tool_name": "list_directory",
        "tool_call_id": "request-1",
    }
    with connection.get_db_connection() as database:
        first_turn = connection.insert_messages(database, session_id, [first_prompt], now)
        connection.insert_messages(database, session_id, [other_prompt], now)
        connection.insert_messages(
            database,
            session_id,
            [
                {**tool_request, "tool_call_ids": ["request-1"], "thinking": "Internal reasoning"},
                {**tool_result, "tool_status": "completed"},
                {"role": "assistant", "content": "Partial reply", "interrupted": True},
            ],
            now,
            turn_id=first_turn,
        )
        replay = connection.get_messages(database, session_id)
        history = connection.get_messages(database, session_id, include_details=True)

    assert replay == [
        {"role": "user", "content": "Legacy prompt"},
        first_prompt,
        {**tool_request, "thinking": "Internal reasoning"},
        tool_result,
        other_prompt,
    ]
    assert [item["id"] for item in history] == [1, 2, 4, 5, 6, 3]
    assert history[2]["tool_call_ids"] == ["request-1"]
    assert "thinking" not in history[2]
    assert history[3]["tool_call_id"] == "request-1"
    assert history[3]["tool_status"] == "completed"
    assert history[4]["content"] == "Partial reply"
    assert history[4]["interrupted"] is True
