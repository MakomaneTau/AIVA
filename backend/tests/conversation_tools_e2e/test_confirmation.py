import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from threading import Event
from urllib.parse import urlsplit
from unittest.mock import Mock

import pytest

import voice_assistant
from app.api import routes
from app.database.connection import get_db_connection
from app.services.tools import application_tools, file_system_tools
from app.services.tools.approvals import ToolApprovalService

from .helpers import post_chat, tool_reply
from .test_streaming import frames, stream


def folder_reply(path="reports"):
    return tool_reply(("create_folder", {"path": path}))


def decision_url(approval, session_id=None):
    session_id = session_id or approval["session_id"]
    return f"/api/conversations/{session_id}/approvals/{approval['approval_id']}/decision"


def decide(client, approval, decision="approve"):
    response = client.post(decision_url(approval), json={"decision": decision})
    assert response.status_code == 200, response.text
    return response.json()


def test_chat_blocks_entire_batch_when_confirmation_is_required(
    chat_client, fake_ollama, workspace, execute_tool
):
    requests = fake_ollama(
        tool_reply(
            ("list_directory", {"path": "."}),
            ("create_folder", {"path": "reports"}),
        )
    )

    result = post_chat(chat_client, "List my files and create a reports folder.")

    assert "confirmation" in result["response"].lower()
    assert "create_folder" in result["response"]
    assert "approval" not in result
    assert len(requests) == 1
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()


@pytest.mark.parametrize("streamed", [False, True])
def test_folder_is_pending_until_approved(chat_client, fake_ollama, workspace, execute_tool, streamed):
    reply = folder_reply()
    requests = fake_ollama(frames(reply) if streamed else reply)
    if streamed:
        events = stream(chat_client, "Create a reports folder.")
        assert [event["type"] for event in events] == ["session", "tool.approval_required", "done"]
        approval = events[1]
    else:
        chat = post_chat(chat_client, "Create a reports folder.")
        approval = chat["approval"]
        assert approval["session_id"] == chat["session_id"]

    destination = workspace / "reports"
    assert approval["status"] == "pending"
    assert approval["tool_name"] == "create_folder"
    assert approval["arguments"] == {"path": "reports"}
    assert approval["action_details"]["workspace"] == str(workspace)
    assert approval["action_details"]["destination"] == str(destination)
    assert datetime.fromisoformat(approval["expires_at"]) > datetime.fromisoformat(approval["created_at"])
    assert len(requests) == 1
    with get_db_connection() as db:
        row = db.execute("SELECT status, result FROM tool_approvals").fetchone()
        assert tuple(row) == ("pending", None)
    assert not destination.exists()
    execute_tool.assert_not_called()

    recorded = decide(chat_client, approval)
    assert recorded["status"] == "succeeded"
    assert recorded["decision"] == "approve"
    assert recorded["result"] == {
        "success": True,
        "tool": "create_folder",
        "result": {"status": "created", "path": "reports"},
    }
    assert destination.is_dir()
    assert decide(chat_client, approval, "reject") == recorded
    execute_tool.assert_called_once_with(tool_name="create_folder", arguments={"path": "reports"}, confirmed=True)


@pytest.mark.parametrize(("decision", "expiry", "status"), [
    ("reject", False, "rejected"),
    ("approve", True, "expired"),
])
def test_folder_is_never_created_after_rejection_or_expiry(
    chat_client, fake_ollama, workspace, execute_tool, decision, expiry, status,
):
    fake_ollama(folder_reply())
    approval = post_chat(chat_client, "Create a reports folder.")["approval"]
    if expiry:
        with get_db_connection() as db:
            expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.execute("UPDATE tool_approvals SET expires_at = ?", (expires_at.isoformat(),))

    recorded = decide(chat_client, approval, decision)
    assert recorded["status"] == status
    assert recorded["decision"] == (None if expiry else decision)
    assert recorded["result"] is None
    assert decide(chat_client, approval) == recorded
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()


def test_decision_requires_original_session_and_stored_arguments(chat_client, fake_ollama, workspace, execute_tool):
    fake_ollama(folder_reply(), {"role": "assistant", "content": "Hello."})
    approval = post_chat(chat_client, "Create a reports folder.")["approval"]
    other_session = post_chat(chat_client, "Hello")["session_id"]

    response = chat_client.post(decision_url(approval, other_session), json={"decision": "approve"})
    assert response.status_code == 404
    response = chat_client.post(
        decision_url(approval), json={"decision": "approve", "arguments": {"path": "other"}},
    )
    assert response.status_code == 422
    with get_db_connection() as db:
        assert db.execute("SELECT status FROM tool_approvals").fetchone()["status"] == "pending"
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()


@pytest.mark.parametrize("path", [
    12,
    "../reports",
    pytest.param("reports./nested", marks=pytest.mark.skipif(os.name != "nt", reason="Windows path alias")),
])
def test_rejects_invalid_arguments_before_creating_approval(chat_client, fake_ollama, workspace, execute_tool, path):
    fake_ollama(frames(folder_reply(path)))
    events = stream(chat_client, "Create a reports folder.")
    assert [event["type"] for event in events] == ["session", "token", "done"]
    assert "couldn't prepare" in events[1]["content"]
    with get_db_connection() as db:
        assert db.execute("SELECT COUNT(*) FROM tool_approvals").fetchone()[0] == 0
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()


def test_changed_workspace_fails_without_executing(
    chat_client, fake_ollama, workspace, execute_tool, monkeypatch,
):
    fake_ollama(folder_reply())
    approval = post_chat(chat_client, "Create a reports folder.")["approval"]
    other_workspace = workspace / "other"
    monkeypatch.setattr(file_system_tools, "WORKSPACE", other_workspace)

    recorded = decide(chat_client, approval)
    assert recorded["status"] == "failed"
    assert "action details changed" in recorded["result"]["error"]
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()
    assert not other_workspace.exists()


@pytest.mark.parametrize("streamed", [False, True])
def test_create_file_requires_approval_and_preserves_content(chat_client, fake_ollama, workspace, streamed):
    content = "# Fibonacci sequence\na, b = 0, 1\nprint('résultat', a + b)\n"
    arguments = {"path": "hello.py", "content": content}
    reply = tool_reply(("create_file", arguments))
    requests = fake_ollama(frames(reply) if streamed else reply)
    prompt = "Create a file called hello.py with code that counts Fibonacci numbers."
    if streamed:
        _, approval, _ = stream(chat_client, prompt)
    else:
        approval = post_chat(chat_client, prompt)["approval"]
    assert any(tool["function"]["name"] == "create_file" for tool in requests[0]["tools"])
    path = workspace / "hello.py"
    assert approval["arguments"] == arguments
    assert approval["action_details"]["destination"] == str(path)
    assert not path.exists()
    result = decide(chat_client, approval)
    assert result["status"] == "succeeded"
    assert result["result"]["result"]["size_bytes"] == len(content.encode())
    assert path.read_bytes() == content.encode()
    assert file_system_tools.ReadTextFileTool().execute({"path": "hello.py"})["content"] == content
    assert decide(chat_client, approval) == result


def test_cli_previews_code_before_spoken_file_approval(chat_client, fake_ollama, workspace, monkeypatch, capsys):
    content = "print('hello')\n"
    fake_ollama(frames(tool_reply(("create_file", {"path": "hello.py", "content": content}))))
    _, event, _ = stream(chat_client, "Create the file")
    path = workspace / "hello.py"
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.speak = Mock(return_value=True)

    def listen():
        assert content in capsys.readouterr().out
        assert str(path) in assistant.speak.call_args.args[0]
        assert not path.exists()
        return "I approve."

    assistant.listen = listen
    monkeypatch.setattr(voice_assistant.httpx, "post", lambda url, json, timeout: chat_client.post(
        urlsplit(url).path, json=json,
    ))
    assistant._decide_approval(voice_assistant.ToolApproval.model_validate(event))
    assert path.read_text() == content
    assistant.speak.assert_called_with("I created the file.")


def test_file_rejection_and_destination_conflict(chat_client, fake_ollama, workspace):
    reply = tool_reply(("create_file", {"path": "hello.py", "content": "print(1)"}))
    fake_ollama(reply, reply)
    path = workspace / "hello.py"
    approval = post_chat(chat_client, "Create the file")["approval"]
    assert decide(chat_client, approval, "reject")["status"] == "rejected"
    assert not path.exists()
    approval = post_chat(chat_client, "Create the file")["approval"]
    path.write_text("keep me")
    assert decide(chat_client, approval)["status"] == "failed"
    assert path.read_text() == "keep me"


@pytest.mark.parametrize("path", ["../hello.py", "hello.exe", "missing/hello.py"])
def test_invalid_create_file_targets_are_blocked(chat_client, fake_ollama, workspace, path):
    fake_ollama(tool_reply(("create_file", {"path": path, "content": "abc"})))
    response = post_chat(chat_client, "Create the file")
    assert "approval" not in response
    assert "couldn't prepare" in response["response"]


def test_move_approval_shows_both_paths_and_moves_only_after_approval(chat_client, fake_ollama, workspace):
    source = workspace / "draft.txt"
    source.write_text("Draft")
    destination = workspace / "final.txt"
    fake_ollama(frames(tool_reply(("move_file", {"source": source.name, "destination": destination.name}))))

    _, approval, _ = stream(chat_client, "Move draft.txt to final.txt.")
    assert approval["type"] == "tool.approval_required"
    assert approval["action_details"]["source"] == str(source)
    assert approval["action_details"]["destination"] == str(destination)
    assert source.is_file()
    assert not destination.exists()
    assert decide(chat_client, approval)["status"] == "succeeded"
    assert not source.exists()
    assert destination.read_text() == "Draft"


def test_launch_approval_shows_executable_and_launches_only_once(chat_client, fake_ollama, workspace, monkeypatch):
    executable = workspace / "notepad.exe"
    executable.touch()
    launch = Mock()
    launcher = routes.conversation_service.tool_executor.registry.get("launch_application")
    monkeypatch.setattr(launcher, "_resolve_application", lambda app_name: str(executable))
    monkeypatch.setattr(application_tools.subprocess, "Popen", launch)
    fake_ollama(tool_reply(("launch_application", {"app_name": "notepad"})))

    approval = post_chat(chat_client, "Open Notepad.")["approval"]
    assert approval["action_details"]["application"] == "notepad"
    assert approval["action_details"]["executable"] == str(executable)
    launch.assert_not_called()

    recorded = decide(chat_client, approval)
    assert recorded["status"] == "succeeded"
    assert recorded["result"]["result"]["application"] == "notepad"
    assert decide(chat_client, approval) == recorded
    launch.assert_called_once_with([str(executable)], shell=False, close_fds=True)


def test_concurrent_approvals_execute_only_once(chat_client, fake_ollama, workspace, monkeypatch):
    fake_ollama(folder_reply())
    approval = post_chat(chat_client, "Create a reports folder.")["approval"]
    executor = routes.conversation_service.tool_executor
    execute = executor.execute
    entered = Event()
    release = Event()
    calls = []

    def delayed_execute(**kwargs):
        calls.append(kwargs)
        entered.set()
        assert release.wait(timeout=5)
        return execute(**kwargs)

    monkeypatch.setattr(executor, "execute", delayed_execute)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(decide, chat_client, approval)
        try:
            assert entered.wait(timeout=5)
            second = pool.submit(decide, chat_client, approval).result(timeout=5)
            assert second["status"] == "executing"
            assert second["decision"] == "approve"
            assert second["result"] is None
            assert not (workspace / "reports").exists()
        finally:
            release.set()
        assert first.result(timeout=5)["status"] == "succeeded"

    assert len(calls) == 1
    assert (workspace / "reports").is_dir()


def test_interrupted_execution_is_uncertain_and_never_replayed(
    chat_client, fake_ollama, workspace, execute_tool, monkeypatch,
):
    fake_ollama(folder_reply())
    approval = post_chat(chat_client, "Create a reports folder.")["approval"]
    service = routes.conversation_service
    execute = service.approvals._execute

    def interrupt(request):
        assert execute(request)["success"]
        raise RuntimeError("Simulated interruption before recording the result")

    monkeypatch.setattr(service.approvals, "_execute", interrupt)
    with pytest.raises(RuntimeError, match="Simulated interruption"):
        decide(chat_client, approval)
    assert (workspace / "reports").is_dir()

    monkeypatch.setattr(service, "approvals", ToolApprovalService(service.tool_executor))
    recorded = decide(chat_client, approval)
    assert recorded["status"] == "executing"
    assert recorded["decision"] == "approve"
    assert recorded["result"] is None
    execute_tool.assert_called_once()


@pytest.mark.parametrize(("reply", "status", "outcome"), [
    ("I approve.", "succeeded", "I created the folder."),
    ("Yes, please.", "succeeded", "I created the folder."),
    ("No, thank you.", "rejected", "Request rejected."),
    ("Yes, but wait.", "failed", "The folder or path already exists."),
    ("", "failed", "The folder or path already exists."),
    (None, "failed", "The folder or path already exists."),
])
def test_cli_speaks_recorded_outcome_after_voice_or_keyboard_decision(
    chat_client, fake_ollama, workspace, monkeypatch, capsys, reply, status, outcome,
):
    fake_ollama(frames(folder_reply()))
    destination = workspace / "reports"
    stream_closed = False

    @contextmanager
    def chat_stream(method, url, **kwargs):
        nonlocal stream_closed
        with chat_client.stream(method, urlsplit(url).path, **kwargs) as response:
            yield response
        stream_closed = True

    def approve(prompt):
        assert status == "failed"
        assert stream_closed
        assert str(workspace) in prompt
        assert str(destination) in prompt
        assert "[a]pprove / [r]eject" in prompt
        assert not destination.exists()
        # Simulate a conflicting file appearing between the prompt and approval.
        destination.write_text("keep me")
        return "a"

    def post_decision(url, *, json, timeout):
        assert timeout > 0
        return chat_client.post(urlsplit(url).path, json=json)

    monkeypatch.setattr(voice_assistant, "SESSION_FILE", workspace / "session.json")
    monkeypatch.setattr(voice_assistant.httpx, "stream", chat_stream)
    monkeypatch.setattr(voice_assistant.httpx, "post", post_decision)
    monkeypatch.setattr("builtins.input", approve)
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.session_id = None
    spoken = []

    def speak(text):
        assert stream_closed
        spoken.append(text)
        return reply is not None

    def listen():
        assert reply is not None
        assert len(spoken) == 1
        assert str(destination) in spoken[0]
        assert not destination.exists()
        return reply

    assistant.speak = speak
    assistant.listen = listen

    assert assistant.process_message("Create a reports folder.") is None
    output = capsys.readouterr().out
    assert f"create_folder [{status}]" in output
    assert len(spoken) == 2
    assert outcome in spoken[-1]
    if status == "failed":
        assert destination.read_text() == "keep me"
    elif status == "succeeded":
        assert destination.is_dir()
    else:
        assert not destination.exists()
    with get_db_connection() as db:
        approval_id = db.execute("SELECT approval_id FROM tool_approvals").fetchone()["approval_id"]
    recorded = decide(chat_client, {"session_id": assistant.session_id, "approval_id": approval_id})
    assert recorded["status"] == status
    assert recorded["decision"] == ("reject" if status == "rejected" else "approve")
    if status == "failed":
        assert recorded["result"]["success"] is False
