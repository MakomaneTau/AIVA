"""Opt-in smoke test for AIVA's chat endpoints and a local Ollama model."""

import ipaddress
import json
import os
from unittest.mock import Mock

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app
from app.services.ai.ollama import InvalidInventory
from app.services.diagnostics import _model_tag
from app.services.tools import file_system_tools


def require_loopback(base_url: str) -> httpx.URL:
    try:
        url = httpx.URL(base_url)
        loopback = url.host == "localhost" or ipaddress.ip_address(url.host).is_loopback
    except (httpx.InvalidURL, ValueError):
        loopback = False
    if not loopback or url.scheme not in ("http", "https") or url.userinfo or url.query or url.fragment:
        pytest.fail("AIVA_LIVE_OLLAMA=1 requires a loopback OLLAMA_URL such as http://localhost:11434.", pytrace=False)
    return url


@pytest.mark.skipif(
    os.getenv("AIVA_LIVE_OLLAMA") != "1",
    reason="Set AIVA_LIVE_OLLAMA=1 to run the live loopback Ollama check.",
)
def test_live_ollama_chat_and_stream_persist_the_same_session(tmp_path, monkeypatch):
    service = routes.conversation_service
    base_url = require_loopback(service.ai.base_url)
    inventory_url = httpx.URL(f"{base_url}/api/tags")
    chat_url = httpx.URL(f"{base_url}/api/chat")
    real_client = httpx.AsyncClient
    model_calls = []

    async def observe(request):
        if request.method == "POST" and request.url == chat_url:
            model_calls.append(json.loads(request.content))
        elif request.method != "GET" or request.url != inventory_url:
            pytest.fail("The live test attempted an unexpected Ollama request.")

    def local_client(**options):
        return real_client(**(options | {
            "trust_env": False, "follow_redirects": False, "event_hooks": {"request": [observe]},
        }))

    monkeypatch.setattr(httpx, "AsyncClient", local_client)
    try:
        installed = anyio.run(service.ai.model_inventory, 3.0)
    except (httpx.RequestError, TimeoutError):
        pytest.fail("Local Ollama is unreachable or timed out. Start it and check OLLAMA_URL.", pytrace=False)
    except (httpx.HTTPStatusError, InvalidInventory):
        pytest.fail("The loopback Ollama endpoint did not return a valid installed-model inventory.", pytrace=False)
    if _model_tag(service.ai.model) not in {_model_tag(name) for name in installed}:
        pytest.fail(
            f"Configured Ollama model {service.ai.model!r} is missing. Install it locally or set OLLAMA_MODEL.",
            pytrace=False,
        )

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "live.db"))
    monkeypatch.setattr(file_system_tools, "WORKSPACE", workspace)
    execute = Mock(side_effect=AssertionError("Tool execution is blocked in the live Ollama check."))
    monkeypatch.setattr(service.tool_executor, "execute", execute)
    monkeypatch.setattr(service, "ollama_tools", [])

    first_prompt = "Describe how rain forms in one short sentence."
    second_prompt = "Explain why clouds look white in one short sentence."
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"message": first_prompt})
        assert response.status_code == 200, response.text
        first = response.json()
        assert first["provider"] == "ollama" and first["model"] == service.ai.model
        assert first["response"].strip()
        session_id = first["session_id"]
        assert session_id

        response = client.post("/api/chat/stream", json={"message": second_prompt, "session_id": session_id})
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
        assert events[0] == {"type": "session", "session_id": session_id}
        assert events[-1] == {"type": "done", "session_id": session_id}
        assert events[1:-1]
        assert all(event["type"] == "token" and event["session_id"] == session_id for event in events[1:-1])
        streamed_reply = "".join(event["content"] for event in events[1:-1])
        assert streamed_reply.strip()

        saved = client.get(f"/api/conversations/{session_id}")
        assert saved.status_code == 200, saved.text
        assert saved.json()["conversation"]["id"] == session_id
        assert [(row["role"], row["content"]) for row in saved.json()["messages"]] == [
            ("user", first_prompt), ("assistant", first["response"]),
            ("user", second_prompt), ("assistant", streamed_reply),
        ]

    assert [call["stream"] for call in model_calls] == [False, True]
    assert all(call["model"] == service.ai.model for call in model_calls)
    assert model_calls[0]["messages"][-1] == {"role": "user", "content": first_prompt}
    assert model_calls[1]["messages"][-3:] == [
        {"role": "user", "content": first_prompt},
        {"role": "assistant", "content": first["response"]},
        {"role": "user", "content": second_prompt},
    ]
    execute.assert_not_called()
    assert not list(workspace.iterdir())
