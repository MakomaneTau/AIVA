import json
from threading import Event

import anyio
import pytest

from app.api import routes
from app.main import app

from .helpers import assistant_reply, tool_reply


def frames(*messages):
    return [{"message": message, "done": False} for message in messages] + [{"done": True}]


def stream(client, prompt, session_id=None):
    response = client.post("/api/chat/stream", json={"message": prompt, "session_id": session_id})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
    assert events[0]["type"] == "session"
    assert all(event["session_id"] == events[0]["session_id"] for event in events)
    return events


def test_stream_runs_tools_and_replays_history(chat_client, fake_ollama, execute_tool):
    list_call = {"id": "ollama-list", "function": {"index": 0, "name": "list_directory", "arguments": {"path": "."}}}
    bad_call = {"id": "ollama-bad", "function": {"index": 1, "name": "read_text_file", "arguments": "not JSON"}}
    requests = fake_ollama(
        frames(
            {"thinking": "Use the workspace tools."},
            assistant_reply("Checking. "),
            {"tool_calls": [list_call]},
            {"tool_calls": [bad_call]},
        ),
        frames(assistant_reply("The "), assistant_reply("workspace is empty.")),
        frames(assistant_reply("I checked the workspace.")),
    )

    events = stream(chat_client, "List the workspace and read notes.txt.")
    session = events[0]["session_id"]
    assert [event["type"] for event in events] == [
        "session", "token", "tool_request", "tool_request", "tool_status", "tool_result",
        "tool_status", "tool_result", "token", "token", "done",
    ]
    assert [event["content"] for event in events if event["type"] == "token"] == [
        "Checking. ", "The ", "workspace is empty.",
    ]
    assert [(event["tool_call_id"], event["status"]) for event in events if event["type"] == "tool_result"] == [
        ("ollama-list", "completed"), ("ollama-bad", "failed"),
    ]
    assert events[3]["arguments"] == "not JSON"
    assert events[7]["result"]["error"] == "Tool arguments must be a valid JSON object."
    execute_tool.assert_called_once_with(tool_name="list_directory", arguments={"path": "."})

    assert all(request["stream"] for request in requests)
    assert {tool["function"]["name"] for tool in requests[0]["tools"]} >= {"list_directory", "read_text_file"}
    assistant, success, failure = requests[1]["messages"][-3:]
    assert assistant["thinking"] == "Use the workspace tools."
    assert assistant["tool_calls"][0] == list_call
    assert assistant["tool_calls"][1]["function"]["arguments"] == {}
    assert success["tool_name"] == "list_directory"
    assert success["tool_call_id"] == "ollama-list"
    assert json.loads(success["content"]) == events[5]["result"]
    assert json.loads(failure["content"]) == events[7]["result"]

    history = chat_client.get(f"/api/conversations/{session}").json()["messages"]
    assert [item["role"] for item in history] == ["user", "assistant", "tool", "tool", "assistant"]
    assert history[1]["tool_call_ids"] == ["ollama-list", "ollama-bad"]
    assert "thinking" not in history[1]
    assert history[3]["tool_arguments"] == "not JSON"
    assert history[4]["content"] == "The workspace is empty."

    assert stream(chat_client, "What happened?", session)[-1]["session_id"] == session
    assert requests[2]["messages"][2:5] == [assistant, success, failure]


def test_stream_blocks_confirmation_batch(chat_client, fake_ollama, execute_tool):
    requests = fake_ollama(frames(tool_reply(("list_directory", {}), ("create_folder", {"path": "reports"}))))
    events = stream(chat_client, "List the workspace and make a folder.")

    assert [event["status"] for event in events if event["type"] == "tool_result"] == [
        "skipped", "confirmation_required",
    ]
    assert "confirmation" in events[-2]["content"]
    assert events[-1]["type"] == "done"
    execute_tool.assert_not_called()
    assert len(requests) == 1


def test_stream_stops_at_tool_iteration_limit(chat_client, fake_ollama, execute_tool, monkeypatch):
    monkeypatch.setattr(routes.conversation_service, "max_tool_iterations", 2)
    reply = frames(tool_reply(("list_directory", {"path": "."})))
    requests = fake_ollama(reply, reply)

    events = stream(chat_client, "Keep listing the workspace.")
    assert events[-1]["type"] == "done"
    assert "maximum number of tool-calling steps" in events[-2]["content"]
    assert len(requests) == execute_tool.call_count == 2


def test_truncated_stream_saves_partial_text_and_can_resume(chat_client, fake_ollama):
    requests = fake_ollama(
        [{"message": assistant_reply("A partial reply"), "done": False}],
        frames(assistant_reply("A complete reply")),
    )

    events = stream(chat_client, "Hello")
    session = events[0]["session_id"]
    assert [event["type"] for event in events] == ["session", "token", "error"]
    assert "before it completed" in events[-1]["message"]
    history = chat_client.get(f"/api/conversations/{session}").json()["messages"]
    assert history[-1]["content"] == "A partial reply"
    assert history[-1]["interrupted"] is True
    assert stream(chat_client, "Try again", session)[-1]["type"] == "done"
    assert requests[-1]["messages"][1:] == [
        {"role": "user", "content": "Hello"},
        {"role": "user", "content": "Try again"},
    ]


def test_stream_unknown_session_returns_404(chat_client):
    response = chat_client.post("/api/chat/stream", json={"message": "Hello", "session_id": "missing"})
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"


@pytest.mark.parametrize("disconnect_at", ["tool_result", "send_error", "tool_running"])
def test_client_disconnect_saves_finished_tool_and_skips_remaining_tools(
    chat_client, fake_ollama, execute_tool, disconnect_at,
):
    requests = fake_ollama(frames(tool_reply(("list_directory", {"path": "."}), ("list_directory", {"path": "."}))))
    body = b'{"message": "List the workspace twice."}'
    events = []

    async def disconnect():
        ready_to_disconnect = anyio.Event()
        received_body = False
        release_tool = Event()

        if disconnect_at == "tool_running":
            def finish_after_disconnect(**kwargs):
                anyio.from_thread.run_sync(ready_to_disconnect.set)
                assert release_tool.wait(3)
                return {"success": True, "result": "Completed while disconnecting"}

            execute_tool.side_effect = finish_after_disconnect

        async def receive():
            nonlocal received_body
            if not received_body:
                received_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            await ready_to_disconnect.wait()
            release_tool.set()
            return {"type": "http.disconnect"}

        async def send(message):
            if message.get("body"):
                events.append(json.loads(message["body"][6:]))
                if events[-1]["type"] == "tool_result":
                    if disconnect_at == "send_error":
                        raise OSError("Client disconnected")
                    ready_to_disconnect.set()
                    await anyio.sleep_forever()

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1", "method": "POST", "scheme": "http", "path": "/api/chat/stream",
            "query_string": b"", "headers": [(b"content-type", b"application/json")],
        }
        with anyio.fail_after(3):
            await app(scope, receive, send)

    anyio.run(disconnect)
    assert len(requests) == 1
    assert events[-1]["type"] == ("tool_status" if disconnect_at == "tool_running" else "tool_result")
    execute_tool.assert_called_once()
    session = events[0]["session_id"]
    history = chat_client.get(f"/api/conversations/{session}").json()["messages"]
    assert [item["role"] for item in history] == ["user", "assistant", "tool", "tool"]
    assert [item["tool_status"] for item in history[2:]] == ["completed", "interrupted"]
