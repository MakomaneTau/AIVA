import json

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app
from app.services.conversation_history import ConversationHistory


@pytest.mark.parametrize("stream", [False, True])
def test_previous_prompts(tmp_path, monkeypatch, stream):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "history.db"))
    model_calls = []

    async def ordinary_reply(messages, tools):
        model_calls.append(messages[-1]["content"])
        body = "Ordinary reply"
        if messages[-1]["content"] == "What did we schedule?":
            body = "Status update. " * 100 + "The observatory maintenance window starts at dawn."
        return {"role": "assistant", "content": body}

    async def ordinary_stream(messages, tools):
        model_calls.append(messages[-1]["content"])
        yield {"role": "assistant", "content": "Ordinary reply"}

    monkeypatch.setattr(routes.conversation_service.ai, "generate_response_with_tools", ordinary_reply)
    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", ordinary_stream)
    with TestClient(app) as client:
        def chat(message, session=None):
            result = client.post("/api/chat", json={"message": message, "session_id": session})
            assert result.status_code == 200
            return result.json()

        assert "no other saved" in chat("previous conversation")["response"]
        older = chat("First saved prompt")["session_id"]
        chat("Second saved prompt", older)
        active = chat("Active prompt")["session_id"]
        def ask(message):
            if not stream:
                return chat(message, active)["response"]
            response = client.post("/api/chat/stream", json={"message": message, "session_id": active})
            events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
            assert events[0] == {"type": "session", "session_id": active}
            assert events[-1] == {"type": "done", "session_id": active}
            assert all(event["session_id"] == active for event in events)
            return "".join(event["content"] for event in events if event["type"] == "token")

        answer = ask("Hey Eva, can you get the chats from the other previous messages?")
        assert answer.splitlines()[1:] == ["1. First saved prompt", "2. Second saved prompt"]
        assert ask("Previous prompts.").splitlines()[1:] == answer.splitlines()[1:]
        messages = client.get(f"/api/conversations/{active}").json()["messages"]
        assert messages[-1]["content"] == answer
        chat("Another saved title")
        for phrase in ("previous conversations", "and gave me a list of the previous conversations you've had."):
            listing = ask(phrase)
            assert listing.index("Another saved title") < listing.index("First saved prompt")
            assert "Second saved prompt" not in listing
            assert "Active prompt" not in listing
            assert "read the chat called" in listing
        assert ask("Read the chat called First saved prompt.").splitlines()[1:] == answer.splitlines()[1:]
        chat("Explain quantum computing in plain language", older)
        topic_answer = ask("Remember a conversation on quantum computing?")
        assert "First saved prompt" in topic_answer
        assert "Explain quantum computing in plain language" in topic_answer
        assert "Remember a conversation" not in ask("Find our chat about quantum computing.")
        chat("What did we schedule?", older)
        assistant_match = ask("Find our previous chat about the maintenance window.")
        assert "What did we schedule?" in assistant_match
        assert "The observatory maintenance window starts at dawn." in assistant_match
        song_request = "Um, do you remember that song that I asked you to solve, what was it?"
        for _ in range(2):
            assert "couldn’t find a saved prompt" in ask(song_request)
        assert model_calls == [
            "First saved prompt", "Second saved prompt", "Active prompt", "Another saved title",
            "Explain quantum computing in plain language", "What did we schedule?",
        ]
        assert ask("Explain the previous conversation feature") == "Ordinary reply"
        assert ask("Explain how previous prompts work") == "Ordinary reply"
        assert model_calls[-2:] == ["Explain the previous conversation feature", "Explain how previous prompts work"]


def test_history_retrieval_pairs_streamed_turns_and_skips_command_echoes(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "history.db"))
    connection.initialize_database()
    now = "2026-01-01T00:00:00+00:00"
    with connection.get_db_connection() as db:
        db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", ("saved", "Survey planning", now, now))
        first = connection.insert_messages(db, "saved", [{"role": "user", "content": "Set up the beacon survey"}], now)
        second = connection.insert_messages(db, "saved", [{"role": "user", "content": "Should we pack lunch?"}], now)
        connection.insert_messages(db, "saved", [
            {"role": "assistant", "content": "The beacon survey uses the north ridge.", "tool_calls": [{}]},
            {"role": "assistant", "content": "A draft route goes through the northern gate.", "interrupted": True},
            {"role": "assistant", "content": "Meet on the south ridge."},
        ], now, turn_id=first)
        connection.insert_messages(db, "saved", [
            {"role": "assistant", "content": "Bring a sandwich."},
        ], now, turn_id=second)
        connection.insert_messages(db, "saved", [
            {"role": "user", "content": "Remember that beacon survey registrations are confidential."},
            {"role": "assistant", "content": "Saved: beacon survey registrations are confidential."},
        ], now)
        connection.insert_messages(db, "saved", [
            {"role": "user", "content": "Summarize the field notes."},
            {"role": "assistant", "content": "Résumé comments. " * 400 + "The wildlife collar needs replacement."},
        ], now)

    history = ConversationHistory()
    result = history.retrieve_relevant_turns("What did we decide for the beacon survey?", "active")
    assert [(item["user"], item["assistant"]) for item in result] == [
        ("Set up the beacon survey", "Meet on the south ridge."),
    ]
    assert history.retrieve_relevant_turns("beacon survey", "saved") == []
    assert history.retrieve_relevant_turns("beacon survey", "saved", before_message_id=second) == result
    assert history.retrieve_relevant_turns("northern gate", "active") == []
    assert history.retrieve_relevant_turns("survey registrations", "active") == []
    excerpt = history.retrieve_relevant_turns("What about the wildlife collar?", "active")[0]["assistant"]
    assert "The wildlife collar needs replacement." in excerpt
    assert len(excerpt.encode("utf-8")) <= 450


def test_continuation_handles_latest_previous_and_title_only_topic(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "history.db"))
    connection.initialize_database()
    with connection.get_db_connection() as db:
        for session, title, date in (
            ("old", "Observatory planning", "2026-01-01"),
            ("new", "Grocery list", "2026-02-01"),
        ):
            db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", (session, title, date, date))
            connection.insert_messages(db, session, [{"role": "user", "content": "We have plans."}], date)

    history = ConversationHistory()
    assert history.resolve_continuation("Can you resume the last conversation?", "new")[0] == "new"
    assert history.resolve_continuation("Continue our previous chat.", "new")[0] == "old"
    assert history.resolve_continuation("Resume the chat about the observatory.", "new")[0] == "old"
    assert history.resolve_continuation("Resume the chat called Missing title.", "new")[0] is None
    assert history.resolve_continuation("Continue writing the schedule.", "new") is None
    assert history.retrieve_relevant_turns("Please continue", "new") == []
