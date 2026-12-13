import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.database import connection
from app.main import app
from app.services.tools import file_system_tools


STAMP = "2026-02-28T22:00:00+00:00"
JOHANNESBURG = timezone(timedelta(hours=2), "Africa/Johannesburg")


@pytest.fixture(params=["/api/chat", "/api/chat/stream"], ids=["http", "sse"])
def recall_api(request, tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", str(tmp_path / "recall.db"))
    monkeypatch.setattr(file_system_tools, "WORKSPACE", tmp_path)
    service = routes.conversation_service
    clock = Mock(return_value=datetime.fromisoformat(STAMP))
    monkeypatch.setattr(service.history, "_clock", clock, raising=False)
    monkeypatch.setattr(service.history, "_local_timezone", JOHANNESBURG, raising=False)
    model = Mock(side_effect=AssertionError("Recall must bypass Ollama"))
    tool = Mock(side_effect=AssertionError("Recall must not execute a tool"))

    async def generate(*args, **kwargs):
        return model(*args, **kwargs)

    async def stream(*args, **kwargs):
        yield model(*args, **kwargs)

    monkeypatch.setattr(service.ai, "generate_response_with_tools", generate)
    monkeypatch.setattr(service.ai, "generate_stream_with_tools", stream)
    monkeypatch.setattr(service.tool_executor, "execute", tool)

    with TestClient(app) as client:
        def ask(message, session="active", *, normal_reply=None, status=200):
            with connection.get_db_connection() as db:
                cutoff = db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
                approvals = db.execute("SELECT COUNT(*) FROM tool_approvals").fetchone()[0]
            model.reset_mock(side_effect=True)
            model.side_effect = AssertionError("Recall must bypass Ollama")
            if normal_reply is not None:
                model.side_effect = None
                model.return_value = {"role": "assistant", "content": normal_reply}
            response = client.post(request.param, json={"message": message, "session_id": session})
            # Check calls even when the route turns an assertion into an HTTP or SSE error.
            assert model.call_count == int(normal_reply is not None), response.text
            tool.assert_not_called()
            assert response.status_code == status, response.text
            with connection.get_db_connection() as db:
                added = db.execute(
                    "SELECT conversation_id, role, content, id, turn_id FROM messages WHERE id > ? ORDER BY id",
                    (cutoff,),
                ).fetchall()
                assert db.execute("SELECT COUNT(*) FROM tool_approvals").fetchone()[0] == approvals
            if status == 404:
                assert response.json() == {"detail": "Conversation not found"}
                assert not added
                return None, ""
            if request.param.endswith("/stream"):
                assert response.headers["content-type"].startswith("text/event-stream")
                events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
                session_id = events[0]["session_id"]
                assert events[0] == {"type": "session", "session_id": session_id}
                assert events[-1] == {"type": "done", "session_id": session_id}
                assert events[1:-1]
                assert all(event["type"] == "token" and event["session_id"] == session_id for event in events[1:-1])
                answer = "".join(event["content"] for event in events[1:-1])
            else:
                body = response.json()
                assert set(body) == {"session_id", "response", "provider", "model"}
                session_id, answer = body["session_id"], body["response"]
            assert session_id and (session is None or session_id == session)
            turn = [row for row in added if row["conversation_id"] == session_id]
            assert [(row["role"], row["content"]) for row in turn] == [
                ("user", message), ("assistant", answer),
            ]
            assert turn[1]["turn_id"] == turn[0]["id"]
            return session_id, answer

        yield ask, clock


def seed_chat(session, title):
    with connection.get_db_connection() as db:
        db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", (session, title, STAMP, STAMP))


def seed_message(session, role, content, stamp=STAMP, *, turn_id=None, **metadata):
    with connection.get_db_connection() as db:
        return connection.insert_messages(
            db, session, [{"role": role, "content": content, **metadata}], stamp, turn_id=turn_id,
        )


def prompts(answer):
    return answer.splitlines()[1:]


def test_previous_two_and_last_three_use_active_user_rows(recall_api):
    ask, _ = recall_api
    seed_chat("active", "University planning")
    seed_chat("other", "Another project")
    seed_message("active", "user", "Our university project starts in May.")
    for index in range(35):
        seed_message("active", "user", f"Long history item {index}.")
    repeated = "Please check the university project budget."
    first = seed_message("active", "user", repeated)
    seed_message("active", "assistant", "Starting a budget check", turn_id=first, tool_calls=[{}])
    seed_message("other", "user", "Can you display the university project budget?")
    second = seed_message("active", "user", repeated)
    seed_message("active", "tool", "Budget payload", turn_id=first)
    seed_message("active", "assistant", "The budget is ready.", turn_id=second)
    seed_message("active", "assistant", "The earlier check is complete.", turn_id=first)

    _, answer = ask("Hey AIVA, could you tell me, what are my previous two prompts, please?")
    assert prompts(answer) == [f"1. {repeated}", f"2. {repeated}"]
    _, again = ask("What are my previous two prompts?")
    assert prompts(again) == prompts(answer)
    _, last_three = ask("What were my last three prompts?")
    assert prompts(last_three) == ["1. Long history item 34.", f"2. {repeated}", f"3. {repeated}"]
    _, twenty = ask("What were my last 20 prompts?")
    assert len(prompts(twenty)) == 20
    assert prompts(twenty)[0] == "1. Long history item 17."
    _, requests = ask("What did I ask you in my last 3 prompts?")
    assert "2" in requests.splitlines()[0]
    assert prompts(requests) == [f"1. {repeated}", f"2. {repeated}"]


@pytest.mark.parametrize("count", ["0", "-1", "21", "twenty-one"])
def test_recall_count_out_of_range(recall_api, count):
    ask, _ = recall_api
    seed_chat("active", "Count tests")
    _, answer = ask(f"What are my last {count} prompts?")
    assert "1" in answer and "20" in answer


def test_first_question_and_previous_completed_response(recall_api):
    ask, _ = recall_api
    seed_chat("active", "Questions")
    seed_chat("other", "Other chat")
    seed_message("other", "user", "Is this another chat?")
    seed_message("other", "assistant", "Yes, it is.")
    seed_message("active", "user", "The university project is underway.")
    seed_message("active", "user", "Summarize the timeline")
    seed_message("active", "user", "Hey AIVA, when is our first deadline")
    seed_message("active", "user", "Follow-up question?")
    assert ask("What was my first question in this conversation?")[1].splitlines()[1:] == [
        "Hey AIVA, when is our first deadline",
    ]

    ordinary = "The first deadline is on Friday."
    assert ask("Explain how previous prompts work", normal_reply=ordinary)[1] == ordinary
    first_recall = ask("What was your previous response?")[1]
    assert first_recall.splitlines()[1:] == [ordinary]
    seed_message("active", "user", "Add the deadline to my calendar")
    seed_message("active", "assistant", "Tool call text", tool_calls=[{}])
    seed_message("active", "tool", "Private payload")
    seed_message("active", "assistant", "Approval required", approval_request_id="approval")
    seed_message("active", "assistant", "Interrupted draft", interrupted=True)
    seed_message("active", "assistant", " ")
    assert ask("What was your previous response?")[1] == first_recall


def test_yesterday_uses_local_calendar_day_and_labels_chats(recall_api):
    ask, clock = recall_api
    seed_chat("active", "University planning")
    seed_chat("other", "Home projects")
    seed_message("active", "user", "Is this before yesterday?", "2026-02-27T21:59:59.999999+00:00")
    seed_message("active", "user", "What is my first appointment?", "2026-02-28T00:00:00+02:00")
    seed_message("active", "user", "This was just a statement.", "2026-02-28T15:00:00+00:00")
    seed_message("other", "user", "Please check the power bill", "2026-02-28T21:59:59.999999+00:00")
    seed_message("other", "user", "Is this today?", STAMP)

    _, answer = ask("What did I ask you yesterday?")
    assert "2026-02-28" in answer
    assert "University planning" in answer and "Home projects" in answer
    assert answer.index("What is my first appointment?") < answer.index("Please check the power bill")
    for excluded in ("before yesterday", "just a statement", "Is this today?"):
        assert excluded not in answer
    _, active_only = ask("What did I ask you yesterday in this conversation?")
    assert "What is my first appointment?" in active_only and "Home projects" not in active_only
    assert clock.call_count == 2


def test_topic_recall_has_labeled_excerpts_from_both_chats(recall_api):
    ask, _ = recall_api
    seed_chat("active", "Coursework")
    seed_chat("other", "Saved plans")
    seed_message("active", "user", "The university project needs a survey.", "2026-02-25T12:00:00+00:00")
    for index in range(35):
        seed_message("active", "user", f"Project unrelated to the topic {index}.")
    saved = seed_message("other", "user", "What did we decide?")
    seed_message("other", "assistant", "Use Python for the university project.", turn_id=saved)
    seed_message("other", "user", "Should we order lunch?")
    seed_message("other", "assistant", "university project approval only", approval_request_id="approval")
    seed_message("other", "assistant", "university project draft only", interrupted=True)
    seed_message("other", "tool", "university project payload only")
    seed_message("active", "user", "What did we discuss about my university project?")
    seed_message("active", "assistant", "university project lookup echo")
    _, answer = ask("What did we discuss about my university project?")
    assert "Coursework" in answer and "2026-02-25" in answer
    assert "Saved plans" in answer and "2026-03-01" in answer
    assert "You" in answer and "The university project needs a survey." in answer
    assert "AIVA" in answer and "Use Python for the university project." in answer
    for excluded in ("approval only", "draft only", "payload only", "lookup echo", "What did we discuss"):
        assert excluded not in answer
    for index in range(7):
        seed_message("other", "user", f"University project milestone {index}.")
    _, capped = ask("What did we discuss about the university project?")
    assert capped.count("milestone") == 5
    assert capped.index("milestone 6") < capped.index("milestone 2")


def test_topic_recall_excludes_rows_added_after_the_request_boundary(recall_api, monkeypatch):
    ask, _ = recall_api
    seed_chat("active", "Active chat")
    seed_chat("other", "Saved chat")
    seed_message("other", "user", "Original observatory plans")
    pending = seed_message("other", "user", "A delayed answer belongs to this turn.")
    dispatch = routes.conversation_service._command_reply

    def interleaved_dispatch(message, session_id, **kwargs):
        seed_message("other", "assistant", "Delayed observatory plans", turn_id=pending)
        seed_message("other", "user", "New observatory plans")
        return dispatch(message, session_id, **kwargs)

    monkeypatch.setattr(routes.conversation_service, "_command_reply", interleaved_dispatch)
    _, answer = ask("What did we discuss about the observatory plans?")
    assert "Original observatory plans" in answer
    assert "Delayed observatory plans" not in answer
    assert "New observatory plans" not in answer


def test_new_empty_and_stale_sessions_and_missing_matches(recall_api):
    ask, _ = recall_api
    seed_chat("empty", "Empty chat")
    seed_chat("other", "Saved chat")
    seed_message("other", "user", "Could we retry?", "2026-02-28T21:00:00+00:00")
    for session in ("empty", None):
        assert "no" in ask("What are my previous two prompts?", session)[1].lower()
    assert "Could we retry?" in ask("What did I ask you yesterday?", None)[1]
    assert "couldn’t find" in ask("What did we discuss about my missing telescope?", "empty")[1]
    assert "no" in ask("What was my first question in this conversation?", "empty")[1].lower()
    assert "no" in ask("What was your previous response?", "empty")[1].lower()
    ask("What are my previous two prompts?", "stale", status=404)
