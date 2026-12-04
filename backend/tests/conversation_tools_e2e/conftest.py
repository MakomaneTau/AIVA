import json
from functools import partial
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app
from app.services.ai import ollama
from app.services.tools import file_system_tools


@pytest.fixture
def chat_client(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "chat.db"))
    with TestClient(app) as client:
        yield client


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    path = tmp_path / "workspace"
    path.mkdir()
    monkeypatch.setattr(file_system_tools, "WORKSPACE", path)
    return path


@pytest.fixture
def fake_ollama(monkeypatch):
    def configure(*replies):
        requests = []

        def respond(request):
            assert request.method == "POST"
            assert request.url.path == "/api/chat"
            reply_index = len(requests)
            assert reply_index < len(replies), "Unexpected Ollama chat request"
            payload = json.loads(request.content)
            requests.append(payload)
            reply = replies[reply_index]
            if payload["stream"]:
                return httpx.Response(200, text="\n".join(map(json.dumps, reply)) + "\n")
            return httpx.Response(200, json={"message": reply})

        client_factory = partial(
            httpx.AsyncClient, transport=httpx.MockTransport(respond)
        )
        monkeypatch.setattr(ollama.httpx, "AsyncClient", client_factory)
        monkeypatch.setattr(routes.conversation_service.ai, "base_url", "http://ollama.test")
        return requests

    return configure


@pytest.fixture
def execute_tool(monkeypatch):
    executor = routes.conversation_service.tool_executor
    execute = Mock(wraps=executor.execute)
    monkeypatch.setattr(executor, "execute", execute)
    return execute
