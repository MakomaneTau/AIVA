import pytest

from .helpers import assistant_reply, post_chat, tool_reply
from .test_confirmation import decide
from .test_streaming import frames, stream


def transcript(client, session):
    return client.get(f"/api/conversations/{session}").json()["messages"]


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("fake", [
    "I created example.py.",
    "Approval required. Create example.py?create_file succeeded.",
])
def test_untrusted_completion(chat_client, workspace, fake_ollama, execute_tool, streamed, fake):
    fake_ollama(frames(assistant_reply(fake)) if streamed else assistant_reply(fake))
    if streamed:
        events = stream(chat_client, "Create example.py")
        session = events[0]["session_id"]
        assert fake not in str(events)
        assert events[-1]["type"] == "done"
    else:
        reply = post_chat(chat_client, "Create example.py")
        session = reply["session_id"]
        assert fake not in reply["response"]
    assert fake not in str(transcript(chat_client, session))
    execute_tool.assert_not_called()
    assert not list(workspace.iterdir())


def test_late_call(chat_client, workspace, fake_ollama):
    fake_ollama(frames(assistant_reply("I cre"), assistant_reply("ated example.py."),
                       tool_reply(("create_file", {"path": "example.py", "content": "pass"}))))
    _, pending, done = stream(chat_client, "Create example.py")
    assert pending["type"] == "tool.approval_required"
    assert done["type"] == "done"
    assert "I created" not in str(transcript(chat_client, pending["session_id"]))
    assert not list(workspace.iterdir())


def chat(client, session, message):
    response = client.post("/api/chat", json={"session_id": session, "message": message})
    assert response.status_code == 200, response.text
    return response.json()


def file_call(path="demo.py"):
    return tool_reply(("create_file", {"path": path, "content": "print(42)\n"}))


def test_workspace_flow(chat_client, workspace, fake_ollama, execute_tool, monkeypatch):
    from app.api import routes
    from app.services.tools import application_tools
    from unittest.mock import Mock

    registry = routes.conversation_service.tool_executor.registry
    launcher = registry.get("launch_application")
    monkeypatch.setattr(launcher, "_resolve_application", lambda name: "wt.exe" if name == "terminal" else None)
    launch = Mock()
    monkeypatch.setattr(application_tools.subprocess, "Popen", launch)
    requests = fake_ollama(
        tool_reply(("create_folder", {"path": "Examples"})),
        frames(file_call("Examples/demo.py")),
        tool_reply(("launch_application", {"app_name": "terminal"})),
    )
    first = post_chat(chat_client, "What are your capabilities?")
    session = first["session_id"]

    def ask(message):
        return chat(chat_client, session, message)

    assert "create file" in first["response"]
    assert str(workspace) in ask("What folder do you have control of?")["response"]
    apps = ask("What applications can you open?")["response"]
    assert "terminal" in apps and "chrome" not in apps
    folder = ask("Create a folder called Examples")["approval"]
    assert not (workspace / "Examples").exists()
    assert decide(chat_client, folder)["status"] == "succeeded"
    _, original, _ = stream(chat_client, "Inside Examples, create a Python file", session)
    assert "pending" in ask("Skip.")["response"]
    assert "awaiting approval" in ask("Did you create the file?")["response"]
    assert "demo.py" in ask("What am I waiting to approve?")["response"]
    pending = ask("Create the file we were discussing.")["approval"]
    assert pending["approval_id"] == original["approval_id"]
    path = workspace / "Examples" / "demo.py"
    assert not path.exists()
    assert decide(chat_client, pending) == decide(chat_client, original)
    assert path.read_text() == "print(42)\n"
    assert execute_tool.call_count == 2
    assert str(path) in ask("Where is the file?")["response"]
    assert f"python '{path}'" in ask("Can you run it?")["response"]
    terminal = ask("Open Terminal")["approval"]
    launch.assert_not_called()
    assert decide(chat_client, terminal)["status"] == "succeeded"
    launch.assert_called_once()
    assert "can't type" in ask("Can you control the application?")["response"]
    assert len(requests) == 3
    monkeypatch.delitem(registry._tools, "create_file")
    assert "create file" not in ask("What can you do?")["response"]


def test_dispute_checks_current_state(chat_client, workspace, fake_ollama, execute_tool):
    fake_ollama(file_call("Jane's $demo.py"))
    action = post_chat(chat_client, "Create a script")["approval"]
    session = action["session_id"]
    decide(chat_client, action)
    path = workspace / action["arguments"]["path"]
    command = chat(chat_client, session, "Run the script")["response"]
    assert "Jane''s $demo.py'" in command
    path.unlink()
    events = stream(chat_client, "The file is not in.", session)
    assert "missing" in events[1]["content"]
    execute_tool.assert_called_with("list_directory", {"path": "."})
    assert not path.exists()
    fresh = chat(chat_client, session, "Try again.")["approval"]
    assert fresh["approval_id"] != action["approval_id"]
    assert fresh["arguments"] == action["arguments"]
    assert not path.exists()
    assert decide(chat_client, fresh)["status"] == "succeeded"
    assert path.read_text() == "print(42)\n"


@pytest.mark.parametrize("state", ["rejected", "expired", "executing"])
def test_retry_requires_new_decision(chat_client, workspace, fake_ollama, state):
    from app.database.connection import get_db_connection

    fake_ollama(file_call())
    action = post_chat(chat_client, "Create demo.py")["approval"]
    session = action["session_id"]
    if state == "rejected":
        decide(chat_client, action, "reject")
    else:
        with get_db_connection() as db:
            db.execute("UPDATE tool_approvals SET status = ?", (state,))
    reply = chat(chat_client, session, "Try again.")
    assert not list(workspace.iterdir())
    if state == "executing":
        assert "unconfirmed" in reply["response"]
        assert "approval" not in reply
        assert decide(chat_client, action)["status"] == "executing"
    else:
        assert state in reply["response"]
        assert decide(chat_client, action)["status"] == state
        assert decide(chat_client, reply["approval"])["status"] == "succeeded"


def test_separate_actions_and_sessions(chat_client, workspace, fake_ollama):
    fake_ollama(file_call(), assistant_reply("Already created other.py."), file_call("other.py"),
                frames(file_call("other.py")))
    original = post_chat(chat_client, "Create demo.py")["approval"]
    session = original["session_id"]
    decide(chat_client, original)
    assert "Already created" not in chat(chat_client, session, "Create other.py")["response"]
    pending = chat(chat_client, session, "Create other.py")["approval"]
    _, again, _ = stream(chat_client, "Please create other.py", session)
    assert again["approval_id"] == pending["approval_id"]
    assert len(chat_client.get(f"/api/conversations/{session}/approvals/pending").json()) == 1
    assert "other.py" not in post_chat(chat_client, "What am I waiting to approve?")["response"]
    assert not (workspace / "other.py").exists()


def test_ambiguous_yes_and_prediction(chat_client, fake_ollama, execute_tool):
    requests = fake_ollama(assistant_reply("Would you like me to open Terminal or explain the output?"),
                           frames(assistant_reply("42")))
    session = post_chat(chat_client, "What are my options?")["session_id"]
    assert "Which" in stream(chat_client, "Yes.", session)[1]["content"]
    assert len(requests) == 1
    events = stream(chat_client, "Predict the program output", session)
    assert "Predicted" in events[1]["content"] and "42" in events[1]["content"]
    execute_tool.assert_not_called()


@pytest.mark.parametrize("voice", ["I approve. Wait, I'm a soldier.", "hit the firewoods, ok?", None])
def test_unintelligible_or_interrupted_prompt_defers(chat_client, workspace, fake_ollama, monkeypatch, voice):
    from unittest.mock import Mock
    import voice_assistant

    fake_ollama(file_call())
    action = post_chat(chat_client, "Create a Python file")["approval"]
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.speak = Mock(return_value=voice is not None)
    assistant.listen = Mock(return_value=voice)
    keyboard = Mock(return_value="s")
    monkeypatch.setattr("builtins.input", keyboard)
    assistant._decide_approval(voice_assistant.ToolApproval.model_validate(action))
    keyboard.assert_called_once()
    assert assistant.listen.call_count == int(voice is not None)
    assert chat_client.get(f"/api/conversations/{action['session_id']}/approvals/pending").json() == [action]
    assert not list(workspace.iterdir())
    assert "print(42)" not in str(assistant.speak.call_args_list)



def test_discussed_code_is_a_proposal_only(chat_client, workspace, fake_ollama):
    fake_ollama(assistant_reply("Example for math/demo.py\n```python\nprint(2)\n```"))
    (workspace / "math").mkdir()
    session = post_chat(chat_client, "Show me a small Python example")["session_id"]
    _, proposal, _ = stream(chat_client, "Create that file.", session)
    assert proposal["arguments"] == {"path": "math/demo.py", "content": "print(2)\n"}
    assert not (workspace / "math/demo.py").exists()


@pytest.mark.parametrize("streamed", [False, True])
def test_bad_call_cannot_confirm(chat_client, workspace, fake_ollama, execute_tool, streamed):
    broken = {"content": "Done!", "tool_calls": [{"function": {"name": "create_file"}}]}
    fake_ollama(frames(broken) if streamed else broken)
    if streamed:
        _, reply, done = stream(chat_client, "Create a file")
        assert done["type"] == "done"
        assert "incomplete" in reply["content"]
    else:
        assert "incomplete" in post_chat(chat_client, "Create a file")["response"]
    assert not list(workspace.iterdir())
    execute_tool.assert_not_called()


def test_interrupted_claim_never_reaches_cli(chat_client, workspace, fake_ollama, monkeypatch, capsys):
    from contextlib import contextmanager
    from unittest.mock import Mock
    import voice_assistant

    fake_ollama(frames(assistant_reply("I created fake.py."))[:-1])

    @contextmanager
    def local_stream(method, url, **kwargs):
        with chat_client.stream(method, "/api/chat/stream", **kwargs) as response:
            yield response

    monkeypatch.setattr(voice_assistant.httpx, "stream", local_stream)
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.session_id = None
    assistant.save_active_session = Mock()
    assistant.speak = Mock()
    assert assistant.process_message("Create fake.py") is None
    assert "I created" not in capsys.readouterr().out
    assert "I created" not in str(transcript(chat_client, assistant.session_id))
    assistant.speak.assert_not_called()
    assert not list(workspace.iterdir())


def test_verification_failure_is_not_absence(chat_client, fake_ollama, workspace, execute_tool):
    fake_ollama(file_call())
    action = post_chat(chat_client, "Create demo.py")["approval"]
    decide(chat_client, action)
    execute_tool.return_value = {"success": False}
    answer = chat(chat_client, action["session_id"], "The file isn't there.")["response"]
    assert "couldn't verify" in answer and "missing" not in answer
    assert (workspace / "demo.py").read_text() == "print(42)\n"



def test_conflicting_content_preserves_reviewed_proposal(chat_client, fake_ollama, workspace):
    fake_ollama(file_call(), tool_reply(("create_file", {"path": "demo.py", "content": "different"})))
    original = post_chat(chat_client, "Create demo.py")["approval"]
    session = original["session_id"]
    response = chat(chat_client, session, "Create demo.py again")
    assert "approval" not in response
    assert chat_client.get(f"/api/conversations/{session}/approvals/pending").json() == [original]
    assert not list(workspace.iterdir())


def test_wrong_tool_cannot_repeat_previous_folder(chat_client, fake_ollama, workspace):
    fake_ollama(frames(tool_reply(("create_folder", {"path": "Examples"}))))
    _, reply, done = stream(chat_client, "Inside Examples, create a Python file")
    assert reply["type"] == "token" and done["type"] == "done"
    assert chat_client.get(f"/api/conversations/{reply['session_id']}/approvals/pending").json() == []
    assert not list(workspace.iterdir())


def test_ambiguous_pending_file_reference(chat_client, workspace, fake_ollama, execute_tool):
    fake_ollama(file_call(), file_call("different.py"))
    first = post_chat(chat_client, "Create demo.py")["approval"]
    session = first["session_id"]
    second = chat(chat_client, session, "Create different.py")["approval"]
    for prompt in ("Yes", "Create that file"):
        answer = chat(chat_client, session, prompt)
        assert "Which" in answer["response"] and "approval" not in answer
    assert chat_client.get(f"/api/conversations/{session}/approvals/pending").json() == [first, second]
    execute_tool.assert_not_called()
    assert not list(workspace.iterdir())

