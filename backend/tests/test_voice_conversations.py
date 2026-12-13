import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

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


@pytest.mark.parametrize("denied", ["Microphone", "Speakers"])
def test_audio_check_is_opt_in_opens_both_devices_and_closes_successes(tmp_path, monkeypatch, capsys, denied):
    import voice_assistant

    class DeviceError(Exception):
        pass

    streams = {"Microphone": Mock(), "Speakers": Mock()}
    calls = {name: Mock(return_value=stream) for name, stream in streams.items()}
    calls[denied].side_effect = [DeviceError(r"Permission denied C:\private"), streams[denied]]
    audio = SimpleNamespace(
        PortAudioError=DeviceError,
        InputStream=calls["Microphone"],
        RawOutputStream=calls["Speakers"],
    )
    monkeypatch.setitem(sys.modules, "sounddevice", audio)
    monkeypatch.setattr(voice_assistant, "AIVAVoiceAssistant", Mock(side_effect=AssertionError("Started voice chat")))
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", tmp_path / "session.json")
    assert voice_assistant.main(["--check-audio"]) == 1
    failed = capsys.readouterr().out
    outcomes = dict(line.split(": ", 1) for line in failed.splitlines())
    assert "permission" in outcomes[denied].lower()
    other = "Speakers" if denied == "Microphone" else "Microphone"
    assert "opened" in outcomes[other].lower()
    assert r"C:\private" not in failed
    assert voice_assistant.main(["--check-audio"]) == 0
    assert audio.InputStream.call_count == audio.RawOutputStream.call_count == 2
    assert streams[denied].mock_calls == [("close", (), {})]
    assert streams[other].mock_calls == [("close", (), {}), ("close", (), {})]
    assert not list(tmp_path.iterdir())


def test_voice_can_retry_audio_and_accept_typed_chat(monkeypatch, capsys):
    import voice_assistant

    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.listen = Mock(side_effect=[OSError(r"Permission denied C:\private"), "The mic works"])
    assistant.process_message = Mock(return_value="Text reply")
    assistant.speak = Mock(return_value=False)
    monkeypatch.setattr("builtins.input", Mock(side_effect=["", "Typed request", "", KeyboardInterrupt]))
    assistant.run()
    assert [call.args[0] for call in assistant.process_message.call_args_list] == ["Typed request", "The mic works"]
    output = capsys.readouterr().out
    assert "Type a message" in output and "Shutting down AIVA" in output
    assert r"C:\private" not in output


def test_voice_approval_and_stream_errors_hide_private_details(monkeypatch, capsys):
    import voice_assistant

    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.session_id = None
    assistant.speak = Mock(return_value=True)
    assistant.listen = Mock(side_effect=RuntimeError(r"Permission denied C:\private"))
    monkeypatch.setattr("builtins.input", Mock(return_value="r"))
    assert assistant._ask_approval("Run the action?") == "reject"

    def respond(request):
        return httpx.Response(200, text='data: {"type":"error","message":"PRIVATE-CREDENTIAL"}\n\n')

    with httpx.Client(transport=httpx.MockTransport(respond)) as test_client:
        monkeypatch.setattr(httpx, "stream", test_client.stream)
        assert assistant.process_message("Hello") is None
    output = capsys.readouterr().out
    assert "C:\\private" not in output and "PRIVATE-CREDENTIAL" not in output


def test_cli_approval_explains_known_failures_without_echoing_unknown_errors(monkeypatch, capsys):
    import voice_assistant

    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.speak = Mock()
    assistant._ask_approval = Mock(return_value="approve")
    approval = voice_assistant.ToolApproval(
        tool_name="create_folder", arguments={"path": "reports"}, action_details={"prompt": "Create reports?"},
        approval_id="approval", session_id="session", created_at="2026-02-01T10:00:00+00:00",
        expires_at="2026-02-01T10:05:00+00:00", status="pending",
    )
    failure = r"The folder or path already exists. C:\private PRIVATE-CREDENTIAL"

    def respond(request):
        recorded = approval.model_copy(update={"status": "failed", "result": {"success": False, "error": failure}})
        return httpx.Response(200, json=recorded.model_dump(mode="json"))

    with httpx.Client(transport=httpx.MockTransport(respond)) as test_client:
        monkeypatch.setattr(httpx, "post", test_client.post)
        assistant._decide_approval(approval)
    assistant.speak.assert_called_once_with("The action failed. Check the target before trying again.")
    assert "PRIVATE-CREDENTIAL" not in capsys.readouterr().out
