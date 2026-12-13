from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

import voice_assistant
from app.database.connection import get_db_connection
from app.services.tools import file_system_tools

from .helpers import assistant_reply, post_chat, tool_reply
from .test_confirmation import decide, folder_reply
from .test_streaming import frames, stream


def pending_url(approval):
    return f"/api/conversations/{approval['session_id']}/approvals/pending"


def history(client, approval):
    return client.get(f"/api/conversations/{approval['session_id']}").json()["messages"]


@pytest.mark.parametrize("streamed", [False, True])
def test_group_approval_replayed_once_in_history(chat_client, workspace, fake_ollama, streamed):
    reply = tool_reply(
        ("create_folder", {"path": "Blue"}),
        ("create_file", {"path": "Blue/red.txt", "content": "red"}),
    )
    followup = assistant_reply("Both succeeded.")
    calls = fake_ollama(frames(reply), frames(followup)) if streamed else fake_ollama(reply, followup)
    if streamed:
        _, approval, _ = stream(chat_client, "Make Blue and red.txt")
    else:
        approval = post_chat(chat_client, "Make Blue and red.txt")["approval"]

    assert approval["tool_name"] == "batch"
    assert "Blue" in approval["action_details"]["prompt"]
    assert "red.txt" in approval["action_details"]["prompt"]
    assert not list(workspace.iterdir())
    assert len(chat_client.get(pending_url(approval)).json()) == 1
    recorded = decide(chat_client, approval)
    assert recorded["status"] == "succeeded"
    assert decide(chat_client, approval) == recorded
    assert (workspace / "Blue").is_dir()
    assert (workspace / "Blue" / "red.txt").read_text() == "red"
    assert chat_client.get(pending_url(approval)).json() == []
    outcomes = [m for m in history(chat_client, approval) if "approval_status" in m]
    assert len(outcomes) == 1
    assert outcomes[0]["approval_id"] == approval["approval_id"]
    sid = approval["session_id"]
    if streamed:
        stream(chat_client, "Did that work?", sid)
    else:
        chat_client.post("/api/chat", json={"message": "Did that work?", "session_id": sid}).raise_for_status()
    assert calls[-1]["messages"][-2]["content"] == outcomes[0]["content"]
    assert "batch succeeded" in outcomes[0]["content"]


def test_group_stops_after_failure_and_reports_skipped_actions(chat_client, workspace, fake_ollama):
    fake_ollama(tool_reply(*[("create_folder", {"path": name}) for name in ("one", "two", "three")]))
    approval = post_chat(chat_client, "Create three folders")["approval"]
    (workspace / "two").write_text("keep me")
    result = decide(chat_client, approval)
    assert result["status"] == "failed"
    first, second, third = result["result"]["result"]
    assert first["success"] and (workspace / "one").is_dir()
    assert "already exists" in second["error"]
    assert (workspace / "two").read_text() == "keep me"
    assert third["skipped"] and not (workspace / "three").exists()
    assert decide(chat_client, approval) == result
    assert history(chat_client, approval)[-1]["approval_status"] == "failed"


@pytest.mark.parametrize("tool", ["edit_file", "delete_file"])
def test_changed_file_blocks_entire_group(chat_client, workspace, fake_ollama, tool, execute_tool):
    path = workspace / "hello.py"
    path.write_text("old")
    args = {"path": path.name}
    if tool == "edit_file":
        args["content"] = "new"
    fake_ollama(tool_reply(("create_folder", {"path": "Blue"}), (tool, args)))
    approval = post_chat(chat_client, "Update workspace")["approval"]
    path.write_text("changed")
    result = decide(chat_client, approval)
    assert result["status"] == "failed"
    assert result["result"]["result"][0]["skipped"]
    assert path.read_text() == "changed"
    execute_tool.assert_not_called()


def test_recover_pending_after_restart_and_review_by_voice(chat_client, workspace, fake_ollama, monkeypatch):
    path = workspace / "hello.py"
    path.write_text("old")
    reply = tool_reply(
        ("edit_file", {"path": path.name, "content": "print('revised')"}),
        ("create_folder", {"path": "Reports"}),
    )
    fake_ollama(reply, folder_reply("other"), frames(tool_reply(("delete_file", {"path": path.name}))))
    approval = post_chat(chat_client, "Edit and make Reports")["approval"]
    other = post_chat(chat_client, "Another chat")["approval"]
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", workspace / "session.json")
    monkeypatch.setattr(voice_assistant, "SpeechToTextService", Mock())
    monkeypatch.setattr(voice_assistant, "TextToSpeechService", Mock())
    monkeypatch.setattr(voice_assistant.httpx, "get", lambda url, timeout: chat_client.get(urlsplit(url).path))
    monkeypatch.setattr(voice_assistant.httpx, "post", lambda url, json, timeout: chat_client.post(
        urlsplit(url).path, json=json,
    ))
    first = voice_assistant.AIVAVoiceAssistant()
    first.session_id = approval["session_id"]
    first.save_active_session()
    first.speak = Mock(return_value=True)
    first.listen = Mock(return_value="skip")
    first.process_message("Pending approvals.")
    assert path.read_text() == "old"
    restarted = voice_assistant.AIVAVoiceAssistant()
    restarted.speak = Mock(return_value=True)
    restarted.listen = Mock(side_effect=["Yes.", "No."])
    restarted.process_message("Review pending approvals")
    assert path.read_text() == "print('revised')"
    assert (workspace / "Reports").is_dir()
    assert "Action 2" in restarted.speak.call_args.args[0]
    _, deletion, _ = stream(chat_client, "Delete hello.py", restarted.session_id)
    restarted.process_message("pending approvals")
    assert path.is_file()
    assert history(chat_client, deletion)[-1]["approval_status"] == "rejected"
    assert chat_client.get(pending_url(other)).json() == [other]
    assert "no pending" in restarted.process_message("pending approvals")


def test_review_expires_stale_request_only_once(chat_client, workspace, fake_ollama, execute_tool):
    fake_ollama(folder_reply(), folder_reply("other"))
    approval = post_chat(chat_client, "Create reports")["approval"]
    other = post_chat(chat_client, "Create the other folder")["approval"]
    with get_db_connection() as db:
        expired = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.execute("UPDATE tool_approvals SET expires_at = ? WHERE approval_id = ?",
                   (expired.isoformat(), approval["approval_id"]))
    assert chat_client.get(pending_url(approval)).json() == []
    assert chat_client.get(pending_url(approval)).json() == []
    assert chat_client.get(pending_url(other)).json() == [other]
    assert decide(chat_client, approval)["status"] == "expired"
    assert [m.get("approval_status") for m in history(chat_client, approval)] == [None, None, "expired"]
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()


def test_delayed_group_rejection_stays_with_original_turn(chat_client, workspace, fake_ollama):
    reply = tool_reply(("create_folder", {"path": "one"}), ("create_folder", {"path": "two"}))
    fake_ollama(reply, frames(assistant_reply("Hello there.")))
    approval = post_chat(chat_client, "Make two folders")["approval"]
    stream(chat_client, "Hi", approval["session_id"])
    assert decide(chat_client, approval, "reject")["status"] == "rejected"
    messages = history(chat_client, approval)
    assert messages[1]["approval_request_id"] == messages[2]["approval_id"]
    assert messages[2]["approval_status"] == "rejected"
    assert messages[3]["content"] == "Hi"
    assert not list(workspace.iterdir())


def test_delete_requires_active_approval_and_leaves_siblings(chat_client, workspace, fake_ollama):
    path = workspace / "old.txt"
    path.write_text("old")
    other = workspace / "other.txt"
    other.write_text("keep")
    fake_ollama(tool_reply(("delete_file", {"path": path.name})))
    approval = post_chat(chat_client, "Delete old.txt")["approval"]
    assert str(path) in approval["action_details"]["prompt"]
    assert path.is_file()
    assert decide(chat_client, approval)["status"] == "succeeded"
    assert not path.exists()
    assert other.read_text() == "keep"
    path.write_text("new")
    decide(chat_client, approval)
    assert path.read_text() == "new"


@pytest.mark.parametrize("tool", [file_system_tools.DeleteFileTool(), file_system_tools.EditFileTool()])
def test_mutations_reject_unsupported_paths_and_files(workspace, tool):
    (workspace / "note.txt").write_bytes(b"\xff")
    (workspace / "app.exe").write_bytes(b"test")
    (workspace / "folder.txt").mkdir()
    for path in ("../outside.txt", "missing.txt", "app.exe", "folder.txt", "note.txt"):
        with pytest.raises(ValueError):
            tool.approval_details({"path": path, "content": "new"})
