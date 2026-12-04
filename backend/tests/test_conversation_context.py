import json

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app
from app.services.ai.context_window import input_budget, message_cost
from app.services.tools import file_system_tools


NOW = "2026-01-01T00:00:00+00:00"


@pytest.fixture(params=[False, True], ids=["chat", "stream"])
def chat_client(request, tmp_path, monkeypatch):
    stream = request.param
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "conversations.db"))
    with TestClient(app) as client:
        def chat(message, session_id=None):
            url = "/api/chat/stream" if stream else "/api/chat"
            response = client.post(url, json={"message": message, "session_id": session_id})
            assert response.status_code == 200
            if not stream:
                body = response.json()
                return body["session_id"], body["response"]
            events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
            assert events[0]["type"] == "session"
            assert events[-1]["type"] == "done"
            assert all(event["session_id"] == events[0]["session_id"] for event in events)
            return events[0]["session_id"], "".join(event["content"] for event in events if event["type"] == "token")

        yield client, chat


@pytest.fixture
def model_requests(monkeypatch):
    requests = []

    def use_replies(*replies):
        def next_reply(messages, tools):
            assert sum(map(message_cost, messages)) <= input_budget(tools)
            requests.append(list(messages))
            return replies[len(requests) - 1]

        async def standard(messages, tools):
            return next_reply(messages, tools)

        async def stream(messages, tools):
            yield next_reply(messages, tools)

        monkeypatch.setattr(routes.conversation_service.ai, "generate_response_with_tools", standard)
        monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", stream)
        return requests

    return use_replies


def seed_chat(session_id, title, turns):
    with connection.get_db_connection() as db:
        db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", (session_id, title, NOW, NOW))
        for user, assistant in turns:
            connection.insert_messages(db, session_id, [
                {"role": "user", "content": user}, {"role": "assistant", "content": assistant},
            ], NOW)


def test_resume_switches_session_and_preserves_saved_transcripts(chat_client, model_requests):
    client, chat = chat_client
    requests = model_requests({"role": "assistant", "content": "Use the south trail."})
    assert chat("Resume the last conversation.")[0] is None
    seed_chat("trail", "Weekend hike", [("Plan the Ridgeway hike", "The south trail is open.")])
    seed_chat("other", "Shopping list", [("Buy rice", "Rice is on the list.")])

    session, acknowledgement = chat("Hey Aiva, could you resume the chat called Weekend Hike?", "other")
    assert session == "trail"
    assert "Weekend hike" in acknowledgement
    assert requests == []
    for name in ("trail", "other"):
        assert len(client.get(f"/api/conversations/{name}").json()["messages"]) == 2

    assert chat("Which route did you suggest?", session) == ("trail", "Use the south trail.")
    assert requests[0][-3:] == [
        {"role": "user", "content": "Plan the Ridgeway hike"},
        {"role": "assistant", "content": "The south trail is open."},
        {"role": "user", "content": "Which route did you suggest?"},
    ]
    assert len(client.get("/api/conversations/trail").json()["messages"]) == 4


def test_retrieves_older_turns_and_explicit_memories_with_recent_history(chat_client, model_requests):
    client, chat = chat_client
    requests = model_requests(*([{"role": "assistant", "content": "Keep monitoring it."}] * 2))
    seed_chat("active", "Orchid project", [
        ("What's the humidity target for the orchid enclosure?", "Start at fifty-five percent."),
        *[(f"Filler question {i}", f"Filler answer {i}") for i in range(27)],
    ])
    seed_chat("saved", "Spring greenhouse", [
        ("Humidity in the orchid enclosure is dropping", "The small vent is still open."),
    ])
    seed_chat("unrelated", "Farm chores", [("Check the wheat silo", "It is ready.")])
    assert client.post("/api/memories", json={"content": "The orchid enclosure has a misting timer."}).is_success
    assert client.post("/api/memories", json={"content": "The wheat silo is out of service."}).is_success

    message = "How should I adjust the orchid enclosure humidity?"
    assert chat(message, "active")[0] == "active"
    assert chat("Tell me more?", "active")[0] == "active"
    references = requests[0][0]["content"]
    assert "fifty-five percent" in references
    assert "The small vent is still open." in references
    assert "misting timer" in references
    assert "wheat silo" not in references
    assert "misting timer" in requests[1][0]["content"]
    assert requests[0][-3:] == [
        {"role": "user", "content": "Filler question 26"},
        {"role": "assistant", "content": "Filler answer 26"},
        {"role": "user", "content": message},
    ]
    assert len(client.get("/api/conversations/active").json()["messages"]) == 60


def test_caps_large_tool_result_without_splitting_the_exchange(chat_client, model_requests, tmp_path, monkeypatch):
    _, chat = chat_client
    monkeypatch.setattr(file_system_tools, "WORKSPACE", tmp_path)
    (tmp_path / "notes.txt").write_text("orchid enclosure\n" * 10_000, encoding="utf-8")
    user = "Read notes.txt and summarize the notes."
    call = {"id": "read-notes", "function": {"name": "read_text_file", "arguments": {"path": "notes.txt"}}}
    requests = model_requests(
        {"role": "assistant", "content": "", "tool_calls": [call]},
        {"role": "assistant", "content": "The notes describe the orchid enclosure."},
    )
    assert "describe the orchid enclosure" in chat(user)[1]
    assert requests[1][-3]["content"] == user
    assert requests[1][-2]["tool_calls"] == [call]
    assert requests[1][-1]["tool_call_id"] == "read-notes"
    assert json.loads(requests[1][-1]["content"])["truncated"] is True
