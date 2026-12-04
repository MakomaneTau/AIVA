import json

from .helpers import assistant_reply, post_chat, tool_reply


def test_chat_reports_malformed_arguments_to_ollama(chat_client, fake_ollama, execute_tool):
    tool_request = tool_reply(
        ("list_directory", "{invalid json"),
        ("read_text_file", '["notes.txt"]'),
    )
    requests = fake_ollama(tool_request, assistant_reply("The tool arguments were invalid."))

    result = post_chat(chat_client, "List my files and read notes.txt.")

    assert result["response"] == "The tool arguments were invalid."
    assert len(requests) == 2
    assert requests[1]["messages"][: -2] == [*requests[0]["messages"], tool_request]
    tool_messages = requests[1]["messages"][-2:]
    assert [message["role"] for message in tool_messages] == ["tool", "tool"]
    assert [json.loads(message["content"]) for message in tool_messages] == [
        {"success": False, "tool": name, "error": "Tool arguments must be a valid JSON object."}
        for name in ("list_directory", "read_text_file")
    ]
    execute_tool.assert_not_called()
