
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes
from app.database import connection

client = TestClient(app)


def test_root_endpoint():

    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["message"] == "Welcome to AIVA"


def test_health_endpoint():

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "application": "AIVA"}


def test_chat_validation():

    response = client.post(
        "/api/chat",
        json={"message": ""}
    )

    assert response.status_code == 422


def test_chat_endpoint(monkeypatch):

    async def fake_chat(message, session_id):

        return {
            "session_id": "test-session",
            "response": "Hello from AIVA!",
            "provider": "ollama",
            "model": "qwen2.5:3b"
        }

    monkeypatch.setattr(
        routes.conversation_service,
        "chat",
        fake_chat
    )

    response = client.post(
        "/api/chat",
        json={
            "message": "Hello AIVA",
            "session_id": None
        }
    )

    assert response.status_code == 200
    assert response.json()["response"] == "Hello from AIVA!"


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/chat/stream"])
def test_chat_validation_does_not_echo_invalid_input(endpoint):
    secret = "PRIVATE-CREDENTIAL"
    response = client.post(endpoint, json={"message": {"content": secret}})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "message"]
    assert secret not in response.text


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize(
    "failure,status,notice", [
        (RuntimeError, 503, "AIVA could not process the request."),
        (httpx.ReadTimeout, 504, "AIVA's AI service timed out."),
        (httpx.ConnectError, 503, "AIVA cannot connect to the local AI service."),
    ],
)
def test_chat_sanitises_errors_and_recovers(endpoint, failure, status, notice, tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", tmp_path / "chat.db")
    secret = r"PRIVATE-CREDENTIAL C:\Users\secret\private-prompt.txt"
    attempts = []
    reply = {"role": "assistant", "content": "The next request worked."}

    def generate():
        attempts.append(1)
        if len(attempts) == 1:
            raise failure(secret)
        return reply

    async def answer(**kwargs):
        return generate()

    async def stream(*args):
        if not attempts:
            yield {"role": "assistant", "content": "Partial reply."}
        yield generate()

    monkeypatch.setattr(routes.conversation_service.ai, "generate_response_with_tools", answer)
    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", stream)
    with TestClient(app) as test_client:
        failed = test_client.post(endpoint, json={"message": "A request"})
        assert secret not in failed.text and "PRIVATE-CREDENTIAL" not in failed.text
        session = None
        if endpoint.endswith("/stream"):
            assert failed.status_code == 200
            events = [json.loads(line[6:]) for line in failed.iter_lines() if line.startswith("data: ")]
            assert [item["type"] for item in events] == ["session", "token", "error"]
            session = events[0]["session_id"]
            assert events[-1] == {"type": "error", "message": notice, "session_id": session}
        else:
            assert failed.status_code == status
            assert failed.json() == {"detail": notice}
        recovered = test_client.post(endpoint, json={"message": "Try again", "session_id": session})
        assert recovered.status_code == 200 and reply["content"] in recovered.text
        assert len(attempts) == 2


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/chat/stream"])
def test_database_failure_before_chat_returns_a_safe_http_error(endpoint, tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", tmp_path / "chat.db")
    with TestClient(app) as test_client:
        monkeypatch.setattr(connection, "DATABASE_PATH", tmp_path / "private-directory" / "aiva.db")
        failed = test_client.post(endpoint, json={"message": "Hello"})
    assert failed.status_code == 503
    assert failed.json() == {"detail": "AIVA could not process the request."}
