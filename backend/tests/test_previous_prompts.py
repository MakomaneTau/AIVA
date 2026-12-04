import json

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app


@pytest.mark.parametrize("stream", [False, True])
def test_previous_prompts(tmp_path, monkeypatch, stream):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "history.db"))

    async def ordinary_reply(messages, tools):
        return {"role": "assistant", "content": "Ordinary reply"}

    async def ordinary_stream(messages, tools):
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
        song_request = "Um, do you remember that song that I asked you to solve, what was it?"
        for _ in range(2):
            assert "couldn’t find a saved prompt" in ask(song_request)
        assert ask("Explain the previous conversation feature") == "Ordinary reply"
