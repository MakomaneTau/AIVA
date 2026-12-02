
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes

client = TestClient(app)


def test_root_endpoint():

    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["message"] == "Welcome to AIVA"


def test_health_endpoint():

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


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
