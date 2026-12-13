import io
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conversation_tools_e2e.helpers import assistant_reply, tool_reply


BACKEND = Path(__file__).resolve().parents[1]
INTERRUPTED = 73


@pytest.fixture
def restart(tmp_path):
    database = tmp_path / "chat.db"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    session = tmp_path / "active_session.json"

    def run(phase, state=None, *, minute=0, exit_code=0):
        result = subprocess.run(
            [sys.executable, "-m", "tests.test_restart_recovery", phase],
            cwd=BACKEND,
            env={
                **os.environ, "DATABASE_PATH": str(database), "AIVA_TIMINGS": "0",
                "AIVA_TEST_WORKSPACE": str(workspace), "AIVA_TEST_SESSION": str(session),
            },
            input=json.dumps({"state": state, "minute": minute}),
            capture_output=True, text=True, encoding="utf-8", timeout=45,
        )
        assert result.returncode == exit_code, f"{phase}\n{result.stdout}\n{result.stderr}"
        if exit_code == 0:
            return json.loads(result.stdout)

    return run, database, workspace


def test_memory_crud_and_legacy_conversation_resume_across_restarts(restart):
    run, database, _ = restart
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript("""
            CREATE TABLE conversations (
                id TEXT PRIMARY KEY, title TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
            );
            INSERT INTO conversations VALUES ('legacy', 'Saved chat', '2026-01-01', '2026-01-01');
            INSERT INTO messages (conversation_id, role, content, created_at) VALUES
                ('legacy', 'user', 'What was the first topic?', '2026-01-01'),
                ('legacy', 'assistant', 'We started with rain.', '2026-01-01');
        """)
    state = run("_create_memory_and_chat")
    state = run("_resume_and_update", state)
    run("_verify_update_and_delete", state)
    run("_verify_deleted", state)


def test_pending_expiry_scope_and_concurrent_decisions_across_restarts(restart):
    run, _, workspace = restart
    state = run("_create_lifecycle")
    assert marker_lines(workspace) == ["completed"]
    state = run("_resume_lifecycle", state, minute=6)
    assert marker_lines(workspace) == ["completed", "pending"]
    run("_verify_terminal", state, minute=12)
    assert marker_lines(workspace) == ["completed", "pending"]


@pytest.mark.parametrize("write_marker", [False, True], ids=["after-claim", "after-side-effect"])
def test_interrupted_claim_remains_unconfirmed_after_process_exit(restart, write_marker):
    run, db_path, workspace = restart
    state = run("_create_interruption")
    run("_interrupt_claim", {**state, "write_marker": write_marker}, exit_code=INTERRUPTED)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute(
            "SELECT status, decision, result FROM tool_approvals WHERE approval_id = ?",
            (state["approval"]["approval_id"],),
        ).fetchone() == ("executing", "approve", None)
    expected = ["marker"] if write_marker else []
    assert marker_lines(workspace) == expected
    run("_review_interrupted", state, minute=10)
    assert marker_lines(workspace) == expected


def test_partially_failed_group_keeps_completed_steps_and_original_turn(restart):
    run, _, workspace = restart
    state = run("_create_group")
    state = run("_decide_group", state)
    assert marker_lines(workspace) == ["one", "two"]
    assert (workspace / "first-step.txt").read_text(encoding="utf-8") == "persisted"
    run("_verify_group", state)
    assert marker_lines(workspace) == ["one", "two"]
    assert (workspace / "first-step.txt").read_text(encoding="utf-8") == "persisted"


def marker_lines(workspace):
    log = workspace / "calls.txt"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def chat(client, message, session=None):
    return request(client, "POST", "/api/chat", json={"message": message, "session_id": session})


def approvals_url(session):
    return f"/api/conversations/{session}/approvals"


def decide(client, approval, decision="approve", *, session=None):
    sid = session or approval["session_id"]
    return client.post(
        f"{approvals_url(sid)}/{approval['approval_id']}/decision", json={"decision": decision},
    )


def history(client, session):
    return request(client, "GET", f"/api/conversations/{session}")["messages"]


def assert_original_turn(approval):
    from app.database.connection import get_db_connection

    with get_db_connection() as db:
        links = db.execute(
            """SELECT turn_id FROM messages
               WHERE conversation_id = ?
                 AND COALESCE(json_extract(metadata, '$.approval_request_id'),
                              json_extract(metadata, '$.approval_id')) = ?
               ORDER BY id""",
            (approval["session_id"], approval["approval_id"]),
        ).fetchall()
        assert len(links) == 2 and links[0][0] == links[1][0] and links[0][0] is not None


def model_responses(service, *responses):
    replies = iter(responses)

    async def reply(*args, **kwargs):
        return next(replies)

    async def stream(*args, **kwargs):
        yield next(replies)

    service.ai.generate_response_with_tools = reply
    service.ai.generate_stream_with_tools = stream


def fake_execute(workspace, **kwargs):
    path = kwargs["arguments"]["path"]
    assert kwargs["confirmed"] is True
    with (workspace / "calls.txt").open("a", encoding="utf-8") as log:
        log.write(path + "\n")
    return {"success": True, "tool": kwargs["tool_name"], "result": {"path": path}}


def voice_client(client):
    def send(incoming):
        response = client.request(
            incoming.method, incoming.url.path, content=incoming.content, headers=incoming.headers,
        )
        return httpx.Response(response.status_code, content=response.content)

    return httpx.Client(transport=httpx.MockTransport(send))


def _create_memory_and_chat(client, service, state):
    import voice_assistant

    memory = request(client, "POST", "/api/memories", json={"content": "Keep the blue notebook", "category": "Notes"})
    model_responses(service, assistant_reply("Rain was the first topic."), assistant_reply("A new chat."))
    with voice_client(client) as voice, patch.object(voice_assistant.httpx, "stream", voice.stream):
        assistant = voice_assistant.AIVAVoiceAssistant()
        assistant.session_id = "legacy"
        assert assistant.process_message("Which topic did we start with?") == "Rain was the first topic."
    other = chat(client, "Start a separate chat")["session_id"]
    return {"memory": memory, "other": other}


def _resume_and_update(client, service, state):
    import voice_assistant
    from app.database.connection import get_db_connection

    memory = state["memory"]
    listed, = request(client, "GET", "/api/memories")
    assert listed == {**memory, "updated_at": memory["created_at"]}
    with get_db_connection() as db:
        assert {"metadata", "turn_id"} <= {row["name"] for row in db.execute("PRAGMA table_info(messages)")}
        assert [tuple(row) for row in db.execute("SELECT metadata, turn_id FROM messages WHERE id <= 2")] == [
            (None, None), (None, None),
        ]
    messages = history(client, "legacy")
    assert [(row["role"], row["content"]) for row in messages] == [
        ("user", "What was the first topic?"), ("assistant", "We started with rain."),
        ("user", "Which topic did we start with?"), ("assistant", "Rain was the first topic."),
    ]
    assert [row["id"] for row in messages] == sorted(row["id"] for row in messages)
    with voice_client(client) as voice, patch.object(voice_assistant.httpx, "stream", voice.stream):
        assistant = voice_assistant.AIVAVoiceAssistant()
        assert assistant.session_id == "legacy"
        recall = assistant.process_message("What were my last two prompts?")
        assert recall.splitlines()[1:] == ["1. What was the first topic?", "2. Which topic did we start with?"]
        assert assistant.process_message("What was your previous response?").endswith("Rain was the first topic.")
        assert assistant.session_id == "legacy"
    assert {row["id"] for row in request(client, "GET", "/api/conversations")} == {"legacy", state["other"]}
    state["updated"] = request(client, "PUT", f"/api/memories/{memory['id']}", json={
        "content": "Keep the red notebook", "category": "Research",
    })
    return state


def _verify_update_and_delete(client, service, state):
    updated, = request(client, "GET", "/api/memories")
    assert updated == {**state["updated"], "created_at": state["memory"]["created_at"]}
    assert updated["content"] == "Keep the red notebook" and updated["category"] == "research"
    assert len(history(client, "legacy")) == 8
    request(client, "DELETE", f"/api/memories/{updated['id']}")
    for session in ("legacy", state["other"]):
        request(client, "DELETE", f"/api/conversations/{session}")


def _verify_deleted(client, service, state):
    assert request(client, "GET", "/api/memories") == []
    assert request(client, "GET", "/api/conversations") == []
    assert client.get("/api/conversations/legacy").status_code == 404


class ApprovalClock:
    minute = 0

    @classmethod
    def now(cls, tz=None):
        return datetime(2028, 1, 1, 0, cls.minute, tzinfo=timezone.utc)


def folder_actions(*names):
    return tool_reply(*[("create_folder", {"path": name}) for name in names])


def _create_lifecycle(client, service, state):
    actions = [folder_actions(name) for name in ("expired", "pending", "rejected", "completed")]
    model_responses(service, *actions, assistant_reply("Another session"))
    expired = chat(client, "First request")["approval"]
    ApprovalClock.minute = 4
    session = expired["session_id"]
    pending, rejected, completed = [chat(client, name, session)["approval"] for name in (
        "Second request", "Third request", "Fourth request",
    )]
    other = chat(client, "Open another conversation")["session_id"]
    assert decide(client, rejected, "reject").json()["status"] == "rejected"
    assert decide(client, completed).json()["status"] == "succeeded"
    original_pending = request(client, "GET", f"{approvals_url(session)}/pending")
    saved = next(row for row in original_pending if row["approval_id"] == pending["approval_id"])
    assert datetime.fromisoformat(saved["expires_at"]) == datetime.fromisoformat(pending["expires_at"]), (
        saved["expires_at"], pending["expires_at"],
    )
    return {"expired": expired, "pending": saved, "rejected": rejected, "completed": completed, "other": other}


def _resume_lifecycle(client, service, state):
    pending = state["pending"]
    session = pending["session_id"]
    assert request(client, "GET", f"{approvals_url(session)}/pending") == [pending]
    assert request(client, "GET", f"{approvals_url(state['other'])}/pending") == []
    execute = service.tool_executor.execute
    wrong = decide(client, pending, session=state["other"])
    assert wrong.status_code == 404
    execute.assert_not_called()
    entered, release = Event(), Event()

    def execute_delayed(**kwargs):
        entered.set()
        assert release.wait(8)
        return execute(**kwargs)

    service.tool_executor.execute = execute_delayed
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(decide, client, pending)
        try:
            assert entered.wait(8)
            in_progress = decide(client, pending, "reject").json()
            assert in_progress["status"] == "executing" and in_progress["result"] is None
            assert request(client, "GET", f"{approvals_url(session)}/pending") == []
            assert request(client, "GET", f"{approvals_url(session)}/unconfirmed") == [in_progress]
        finally:
            release.set()
        assert first.result(timeout=8).json()["status"] == "succeeded"
    execute.assert_called_once()
    return state


def _verify_terminal(client, service, state):
    assert request(client, "GET", f"{approvals_url(state['pending']['session_id'])}/unconfirmed") == []
    for name, status in (("expired", "expired"), ("rejected", "rejected"),
                         ("completed", "succeeded"), ("pending", "succeeded")):
        approval = state[name]
        recorded = decide(client, approval).json()
        assert recorded["status"] == status
        assert datetime.fromisoformat(recorded["expires_at"]) == datetime.fromisoformat(approval["expires_at"])
        assert decide(client, approval, "reject").json() == recorded
        outcomes = [row for row in history(client, approval["session_id"])
                    if row.get("approval_id") == approval["approval_id"]]
        assert len(outcomes) == 1 and outcomes[0]["approval_status"] == status
        assert_original_turn(approval)
    service.tool_executor.execute.assert_not_called()


def _create_interruption(client, service, state):
    model_responses(service, folder_actions("marker"), assistant_reply("Another session"))
    return {"approval": chat(client, "Create a marker")["approval"],
            "other": chat(client, "Other session")["session_id"]}


def _interrupt_claim(client, service, state):
    from app.database.connection import get_db_connection

    execute = service.approvals._execute

    def interrupt(approval):
        with get_db_connection() as db:
            row = db.execute("SELECT status, result FROM tool_approvals WHERE approval_id = ?",
                             (approval.approval_id,)).fetchone()
            assert tuple(row) == ("executing", None)
        if state["write_marker"]:
            assert execute(approval)["success"]
        os._exit(INTERRUPTED)

    service.approvals._execute = interrupt
    decide(client, state["approval"])
    pytest.fail("The deliberate interruption did not run")


def _review_interrupted(client, service, state):
    import voice_assistant

    approval = state["approval"]
    session = approval["session_id"]
    before = history(client, session)
    assert len(before) == 2 and before[1]["approval_request_id"] == approval["approval_id"]
    assert request(client, "GET", f"{approvals_url(session)}/pending") == []
    recorded, = request(client, "GET", f"{approvals_url(session)}/unconfirmed")
    assert recorded["approval_id"] == approval["approval_id"]
    assert recorded["status"] == "executing" and recorded["decision"] == "approve" and recorded["result"] is None
    with voice_client(client) as voice, patch.object(voice_assistant.httpx, "get", voice.get):
        assistant = voice_assistant.AIVAVoiceAssistant()
        assistant.session_id = session
        with patch.object(assistant, "_decide_approval") as actionable, redirect_stdout(io.StringIO()) as output:
            assistant.process_message("pending approvals")
        actionable.assert_not_called()
        text = output.getvalue().lower()
        assert "outcome unconfirmed" in text and "verify the target" in text and "marker" in text, text
    assert decide(client, approval).json() == recorded
    assert decide(client, approval, "reject").json() == recorded
    assert decide(client, approval, session=state["other"]).status_code == 404
    assert request(client, "GET", f"{approvals_url(session)}/unconfirmed") == [recorded]
    assert request(client, "GET", f"{approvals_url(state['other'])}/unconfirmed") == []
    assert client.get(f"{approvals_url('missing')}/unconfirmed").status_code == 404
    assert history(client, session) == before
    service.tool_executor.execute.assert_not_called()


def _create_group(client, service, state):
    model_responses(service, folder_actions("one", "two", "three"), assistant_reply("Later reply"))
    approval = chat(client, "Create three folders")["approval"]
    chat(client, "Later turn", approval["session_id"])
    return {"approval": approval}


def _decide_group(client, service, state):
    workspace = Path(os.environ["AIVA_TEST_WORKSPACE"])
    execute = service.tool_executor.execute

    def partial_failure(**kwargs):
        result = execute(**kwargs)
        if kwargs["arguments"]["path"] == "two":
            return {"success": False, "tool": kwargs["tool_name"], "error": "simulated failure"}
        (workspace / "first-step.txt").write_text("persisted", encoding="utf-8")
        return result

    service.tool_executor.execute = partial_failure
    state["recorded"] = decide(client, state["approval"]).json()
    assert execute.call_count == 2
    return state


def _verify_group(client, service, state):
    approval = state["approval"]
    recorded = decide(client, approval).json()
    assert recorded == state["recorded"] and recorded["status"] == "failed"
    first, second, third = recorded["result"]["result"]
    assert first["success"] and second["error"] == "simulated failure" and third["skipped"]
    assert [row.get("approval_status") for row in history(client, approval["session_id"])] == [
        None, None, "failed", None, None,
    ]
    assert_original_turn(approval)
    service.tool_executor.execute.assert_not_called()


if __name__ == "__main__":
    from app.api.routes import conversation_service
    from app.database.connection import DATABASE_PATH
    from app.main import app
    from app.services.tools import approvals, file_system_tools
    import voice_assistant

    assert DATABASE_PATH == os.environ["DATABASE_PATH"]
    workspace = Path(os.environ["AIVA_TEST_WORKSPACE"])
    file_system_tools.WORKSPACE = workspace
    voice_assistant.SESSION_FILE = Path(os.environ["AIVA_TEST_SESSION"])
    payload = json.load(sys.stdin)
    ApprovalClock.minute = payload["minute"]
    approvals.datetime = ApprovalClock
    model_responses(conversation_service)
    conversation_service.tool_executor.execute = Mock(side_effect=lambda **kwargs: fake_execute(workspace, **kwargs))
    with TestClient(app) as client, redirect_stdout(sys.stderr):
        result = globals()[sys.argv[1]](client, conversation_service, payload["state"])
    print(json.dumps(result))
