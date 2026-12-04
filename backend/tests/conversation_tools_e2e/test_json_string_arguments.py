import json

from .helpers import assistant_reply, post_chat, tool_reply


def test_chat_executes_tool_with_json_string_arguments(chat_client, fake_ollama, workspace):
    (workspace / "notes.txt").write_text("AIVA test notes", encoding="utf-8")
    requests = fake_ollama(
        tool_reply(("read_text_file", '{"path": "notes.txt"}')),
        assistant_reply("I read the notes."),
    )

    result = post_chat(chat_client, "Read notes.txt.")

    assert result["response"] == "I read the notes."
    assert len(requests) == 2
    tool_message = requests[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    tool_result = json.loads(tool_message["content"])
    assert tool_result["success"] is True
    assert tool_result["tool"] == "read_text_file"
    assert tool_result["result"]["content"] == "AIVA test notes"
