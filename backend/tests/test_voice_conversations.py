import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app


@pytest.fixture
def voice_backend(tmp_path, monkeypatch):
    pytest.importorskip("winsound")
    import voice_assistant

    session_file = tmp_path / "active_session.json"
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", session_file)
    monkeypatch.setattr(voice_assistant, "SpeechToTextService", lambda model_size: None)
    monkeypatch.setattr(voice_assistant, "TextToSpeechService", lambda: None)
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "voice.db"))
    model_calls = []

    async def reply(messages, tools):
        model_calls.append(messages)
        yield {"role": "assistant", "content": "Model reply"}

    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", reply)
    with TestClient(app) as client:
        def send_to_backend(request):
            response = client.request(
                request.method,
                request.url.path,
                headers=dict(request.headers),
                content=request.content,
            )
            return httpx.Response(
                response.status_code,
                headers=dict(response.headers),
                content=response.content,
            )

        with httpx.Client(transport=httpx.MockTransport(send_to_backend)) as desktop_client:
            monkeypatch.setattr(httpx, "stream", desktop_client.stream)
            yield voice_assistant.AIVAVoiceAssistant, client, session_file, model_calls


def test_voice_resumes_named_conversation_after_restart(voice_backend):
    make_assistant, _, session_file, model_calls = voice_backend
    assistant = make_assistant()
    assert assistant.process_message("Plan the Cedar hike.") == "Model reply"
    hike_session = assistant.session_id
    assistant.clear_active_session()
    assert assistant.process_message("Review the budget.") == "Model reply"
    assert assistant.session_id != hike_session

    assistant.process_message("Resume the chat called Plan the Cedar hike.")
    assert assistant.session_id == hike_session
    assert json.loads(session_file.read_text(encoding="utf-8"))["session_id"] == hike_session
    assert len(model_calls) == 2

    restarted = make_assistant()
    assert restarted.session_id == hike_session
    assert restarted.process_message("When should we leave?") == "Model reply"
    assert [(item["role"], item["content"]) for item in model_calls[-1][1:]] == [
        ("user", "Plan the Cedar hike."),
        ("assistant", "Model reply"),
        ("user", "When should we leave?"),
    ]


def test_voice_keeps_active_conversation_during_backend_outage(voice_backend, monkeypatch):
    make_assistant, _, session_file, _ = voice_backend
    assistant = make_assistant()
    assistant.process_message("Plan the Cedar hike.")
    hike_session = assistant.session_id

    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("Backend is offline.")

    online_stream = httpx.stream
    monkeypatch.setattr(httpx, "get", unavailable)
    monkeypatch.setattr(httpx, "stream", unavailable)
    restarted = make_assistant()
    assert restarted.process_message("Where were we?") is None
    assert restarted.session_id == hike_session
    assert json.loads(session_file.read_text(encoding="utf-8"))["session_id"] == hike_session

    monkeypatch.setattr(httpx, "stream", online_stream)
    assert restarted.process_message("Where were we?") == "Model reply"
    assert restarted.session_id == hike_session


def test_voice_starts_fresh_after_saved_conversation_is_deleted(voice_backend):
    make_assistant, client, session_file, model_calls = voice_backend
    assistant = make_assistant()
    assistant.process_message("Plan the Cedar hike.")
    hike_session = assistant.session_id
    assert client.delete(f"/api/conversations/{hike_session}").is_success

    restarted = make_assistant()
    assert restarted.session_id == hike_session
    assert restarted.process_message("Start the budget.") == "Model reply"
    assert restarted.session_id != hike_session
    assert json.loads(session_file.read_text(encoding="utf-8"))["session_id"] == restarted.session_id
    assert len(model_calls) == 2
    transcript = client.get(f"/api/conversations/{restarted.session_id}").json()["messages"]
    assert [message["content"] for message in transcript] == ["Start the budget.", "Model reply"]
