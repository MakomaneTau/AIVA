import json

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app


@pytest.mark.parametrize("stream", [False, True])
def test_explicit_memory_commands(tmp_path, monkeypatch, stream):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "memory.db"))
    model_calls = []

    async def generate_response_with_tools(messages, tools):
        model_calls.append(messages)
        return {"role": "assistant", "content": "Ordinary reply"}

    async def generate_stream_with_tools(messages, tools):
        model_calls.append(messages)
        yield {"role": "assistant", "content": "Ordinary reply"}

    monkeypatch.setattr(routes.conversation_service.ai, "generate_response_with_tools", generate_response_with_tools)
    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", generate_stream_with_tools)

    with TestClient(app) as client:
        session_id = None
        transcript = []

        def ask(message):
            nonlocal session_id
            endpoint = "/api/chat/stream" if stream else "/api/chat"
            response = client.post(endpoint, json={"message": message, "session_id": session_id})
            assert response.status_code == 200
            if stream:
                events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
                assert events[0]["type"] == "session"
                assert events[-1]["type"] == "done"
                session_id = events[-1]["session_id"]
                assert all(event["session_id"] == session_id for event in events)
                assert all(event["type"] == "token" for event in events[1:-1])
                answer = "".join(event["content"] for event in events[1:-1])
            else:
                answer = response.json()["response"]
                session_id = response.json()["session_id"]
            transcript.extend([("user", message), ("assistant", answer)])
            return answer

        assert ask("What do you remember about me?") == "I don't have any saved memories yet."
        assert ask("Remember that.") == "What would you like me to remember?"
        assert ask("Forget") == "What would you like me to forget?"

        assert ask("Remember that I prefer JavaScript.") == "I've saved that to memory: I prefer JavaScript."
        assert "I've saved" in ask("Please remember that my favourite game is The Witcher.")
        related_memory = "I prefer JavaScript for frontend work."
        response = client.post("/api/memories", json={"content": related_memory, "category": "work"})
        assert response.status_code == 200

        listing = ask("Show me my memories.")
        assert "I prefer JavaScript. (Category: general)" in listing
        assert "my favourite game is The Witcher. (Category: general)" in listing
        assert f"{related_memory} (Category: work)" in listing
        assert "More than one" in ask("Forget JavaScript.")
        assert len(client.get("/api/memories").json()) == 3

        assert ask("Forget that I PREFER JAVASCRIPT!") == "I've forgotten this memory: I prefer JavaScript."
        assert ask("Forget JavaScript.") == f"I've forgotten this memory: {related_memory}"
        assert "couldn't find" in ask("Forget that I prefer JavaScript.")
        assert "The Witcher" in ask("What have you remembered?")
        assert model_calls == []

        assert ask("I prefer Rust.") == "Ordinary reply"
        assert ask("Translate 'what do you remember' into French.") == "Ordinary reply"
        assert ask("Tell me about The Witcher.") == "Ordinary reply"
        assert len(model_calls) == 3
        assert "my favourite game is The Witcher." in model_calls[-1][0]["content"]
        assert [item["content"] for item in client.get("/api/memories").json()] == [
            "my favourite game is The Witcher."
        ]

        chat = client.get(f"/api/conversations/{session_id}").json()
        assert [(item["role"], item["content"]) for item in chat["messages"]] == transcript
