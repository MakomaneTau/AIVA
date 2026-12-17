from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

import voice_assistant
from .helpers import assistant_reply, post_chat, tool_reply
from .test_confirmation import decide
from .test_streaming import frames, stream

MOVES = "move Problem1.py into Reports folder and move palindrome.py into projects folder"
COMBINED = "Create two Python scripts in Projects that solve basic programming problems and move palidrome.py to Reports"
SCRIPTS = [
    ("create_file", {"path": f"Projects/{name}.py", "content": code})
    for name, code in [("square", "print(4**2)"), ("sum", "print(sum(range(5)))")]
]


def move(name, folder="Reports"):
    return "move_file", {"source": name, "destination": f"{folder}/{Path(name).name}"}


@pytest.fixture
def folders(workspace):
    (workspace / "Projects").mkdir()
    (workspace / "Reports").mkdir()
    return workspace


@pytest.mark.parametrize("streamed", [True, False])
def test_move_paths_before_decision(chat_client, folders, fake_ollama, streamed):
    paths = ["Projects/problem1.py", "Reports/palindrome.py"]
    for name in paths:
        (folders / name).write_text(name)
    reply = tool_reply(move("Problem1.py"), move("palindrome.py", "projects"))
    fake_ollama(frames(reply) if streamed else reply)
    proposal = stream(chat_client, MOVES)[1] if streamed else post_chat(chat_client, MOVES)["approval"]
    actions = proposal["arguments"]["actions"]
    for item, name, dest in zip(actions, paths, ["Reports/problem1.py", "Projects/palindrome.py"]):
        assert item["action_details"]["source"] == str(folders / name)
        assert item["action_details"]["destination"] == str(folders / dest)
        assert str(folders / name) in proposal["action_details"]["prompt"]
        assert str(folders / dest) in proposal["action_details"]["prompt"]
        assert (folders / name).read_text() == name and not (folders / dest).exists()
    assert decide(chat_client, proposal)["status"] == "succeeded"
    assert (folders / "Reports/problem1.py").read_text() == paths[0]
    assert (folders / "Projects/palindrome.py").read_text() == paths[1]
    assert all(not (folders / name).exists() for name in paths)


@pytest.mark.parametrize("source", ["draft.py", "Old/draft.py"])
def test_duplicates_or_explicit_missing(chat_client, folders, fake_ollama, source):
    (folders / "Projects/draft.py").touch()
    if "/" not in source:
        (folders / "draft.py").touch()
    fake_ollama(tool_reply(move("draft.py")))
    answer = post_chat(chat_client, f"Move {source} to Reports")
    assert "approval" not in answer
    assert str(Path("Projects/draft.py")) in answer["response"]
    assert str(Path(source)) in answer["response"]


@pytest.mark.parametrize("mode", ["complete", "missing", "prose", "partial"])
def test_combined(chat_client, folders, fake_ollama, mode):
    if mode != "missing":
        (folders / "palindrome.py").write_text("original")
    reply = tool_reply(*SCRIPTS, move("palidrome.py"))
    if mode == "prose":
        reply = assistant_reply("I can do that.")
    if mode == "partial":
        reply = tool_reply(*SCRIPTS)
    fake_ollama(frames(reply))
    _, event, done = stream(chat_client, COMBINED)
    assert done["type"] == "done"
    assert not list((folders / "Projects").iterdir())
    if mode != "complete":
        assert event["type"] == "token"
        assert "palidrome.py" in event["content"] and "Projects" in event["content"]
        assert "Reports" in event["content"]
        assert chat_client.get(f"/api/conversations/{event['session_id']}/approvals/pending").json() == []
        return
    actions = event["arguments"]["actions"]
    assert [a["arguments"] for a in actions[:2]] == [args for _, args in SCRIPTS]
    assert actions[2]["action_details"]["source"] == str(folders / "palindrome.py")
    assert actions[2]["action_details"]["destination"] == str(folders / "Reports/palindrome.py")
    assert decide(chat_client, event)["status"] == "succeeded"
    assert (folders / "Reports/palindrome.py").read_text() == "original"
    for _, args in SCRIPTS:
        assert (folders / args["path"]).read_text() == args["content"]


@pytest.mark.parametrize("streamed", [True, False])
def test_search_is_not_discussion(chat_client, workspace, fake_ollama, streamed):
    (workspace / "Leetcode").mkdir()
    path = workspace / "Leetcode/recursion_example.py"
    path.touch()
    replies = [tool_reply(("search_files", {"query": "recursive_example"})),
               assistant_reply("The recursive Fibonacci example we discussed earlier."),
               assistant_reply("I remember it from before.")]
    fake_ollama(*(frames(item) if streamed else item for item in replies))
    if streamed:
        events = stream(chat_client, "Search for recursive_example")
        answer = "".join(e.get("content", "") for e in events)
        session = events[0]["session_id"]
    else:
        result = post_chat(chat_client, "Search for recursive_example")
        answer, session = result["response"], result["session_id"]
    assert str(path.relative_to(workspace)) in answer and "discussed" not in answer
    text = chat_client.post("/api/chat", json={"message": "When did we discuss it?", "session_id": session}).json()
    assert "verify" in text["response"]
    assert "we discussed" not in chat_client.get(f"/api/conversations/{session}").text



def test_choose_source_preserves_script_previews(chat_client, folders, fake_ollama, monkeypatch, capsys):
    for directory in ("Left", "Right"):
        (folders / directory).mkdir()
        (folders / directory / "palindrome.py").write_text(directory)
    calls = fake_ollama(tool_reply(*SCRIPTS, move("palidrome.py")))
    result = post_chat(chat_client, COMBINED)
    assert "approval" not in result
    for name in ("Left", "Right", "square.py", "sum.py"):
        assert name in result["response"]
    _, proposal, _ = stream(chat_client, "Use Right/palindrome.py", result["session_id"])
    assert len(calls) == 1
    assert proposal["tool_name"] == "batch"
    assert "Right" in proposal["action_details"]["prompt"]
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.speak = Mock(return_value=True)
    assistant.listen = Mock(return_value="I approve. Wait, no.")
    keyboard = Mock(return_value="s")
    monkeypatch.setattr("builtins.input", keyboard)
    assistant._decide_approval(voice_assistant.ToolApproval.model_validate(proposal))
    keyboard.assert_called_once()
    printed = capsys.readouterr().out
    for _, args in SCRIPTS:
        assert args["content"] in printed and args["content"] not in str(assistant.speak.call_args_list)
    assert not list((folders / "Projects").iterdir())
    assert decide(chat_client, proposal)["status"] == "succeeded"
    assert (folders / "Reports/palindrome.py").read_text() == "Right"
    assert (folders / "Left/palindrome.py").read_text() == "Left"


def test_stale_move_reports_failure_and_skipped_path(chat_client, folders, fake_ollama, monkeypatch, capsys):
    first = folders / "Projects/problem1.py"
    second = folders / "Reports/palindrome.py"
    first.touch()
    second.touch()
    fake_ollama(frames(tool_reply(move("Problem1.py"), move("palindrome.py", "projects"))))
    _, approval, _ = stream(chat_client, MOVES)
    first.rename(folders / first.name)
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.speak = Mock(return_value=True)
    assistant.listen = Mock(return_value="I approve.")
    monkeypatch.setattr(voice_assistant.httpx, "post", lambda url, json, timeout: chat_client.post(
        urlsplit(url).path, json=json,
    ))
    assistant._decide_approval(voice_assistant.ToolApproval.model_validate(approval))
    summary = assistant.speak.call_args.args[0]
    assert summary in capsys.readouterr().out
    assert "failed" in summary and "missing" in summary and "fresh approval" in summary
    assert "skipped" in summary and first.name in summary and second.name in summary
    recorded = decide(chat_client, approval)
    assert recorded["status"] == "failed"
    assert recorded["result"]["result"][1]["skipped"]
    assert (folders / first.name).is_file() and second.is_file()
    assert not (folders / "Reports/problem1.py").exists()


def test_session_discussion_and_explicit_saved_lookup(chat_client, fake_ollama):
    calls = fake_ollama(assistant_reply("Fibonacci uses the previous two numbers."))
    original = post_chat(chat_client, "Explain Fibonacci")
    session = original["session_id"]
    stamp = chat_client.get(f"/api/conversations/{session}").json()["messages"][0]["created_at"]
    from datetime import datetime
    date = str(datetime.fromisoformat(stamp).astimezone().date())
    question = "When did we discuss Fibonacci?"
    assert date in stream(chat_client, question, session)[1]["content"]
    fresh = post_chat(chat_client, question)
    assert "can't verify" in fresh["response"] and date not in fresh["response"]
    saved = stream(chat_client, "When did we discuss Fibonacci in a previous chat?", fresh["session_id"])
    assert date in saved[1]["content"] and "Explain Fibonacci" in saved[1]["content"]
    assert len(calls) == 1



def test_move_into_planned_folder(chat_client, workspace, fake_ollama):
    (workspace / "draft.py").write_text("draft")
    fake_ollama(tool_reply(("create_folder", {"path": "Reports"}), move("draft.py")))
    proposal = post_chat(chat_client, "Create Reports and move draft.py to Reports")["approval"]
    assert not (workspace / "Reports").exists()
    assert decide(chat_client, proposal)["status"] == "succeeded"
    assert (workspace / "Reports/draft.py").read_text() == "draft"


def test_missing_script_content_blocks_whole_request(chat_client, folders, fake_ollama):
    (folders / "palindrome.py").touch()
    fake_ollama(tool_reply(SCRIPTS[0], ("create_file", {"path": "Projects/second.py"}), move("palidrome.py")))
    reply = post_chat(chat_client, COMBINED)
    assert "approval" not in reply
    assert "contents are missing" in reply["response"]
    for name in ("second.py", "square.py", "palindrome.py"):
        assert name in reply["response"]
    assert not list((folders / "Projects").iterdir())
    assert (folders / "palindrome.py").is_file()

