import json

from .helpers import assistant_reply, post_chat, tool_reply


def test_chat_executes_tool_and_sends_result_to_ollama(chat_client, fake_ollama, workspace):
    documents = workspace / "documents"
    documents.mkdir()
    (documents / "notes.txt").write_text("Hello", encoding="utf-8")
    tool_request = tool_reply(("list_directory", {"path": "documents"}))
    answer = "I found notes.txt."
    requests = fake_ollama(tool_request, assistant_reply(answer))

    prompt = "List the files in documents."
    result = post_chat(chat_client, prompt)

    assert result["response"] == answer
    assert len(requests) == 2
    assert requests[1]["messages"][:-1] == [*requests[0]["messages"], tool_request]
    tool_message = requests[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert json.loads(tool_message["content"]) == {
        "success": True,
        "tool": "list_directory",
        "result": {
            "path": "documents",
            "entries": [{"name": "notes.txt", "type": "file", "size_bytes": 5}],
        },
    }

    history = chat_client.get(f"/api/conversations/{result['session_id']}")
    assert history.status_code == 200, history.text
    messages = history.json()["messages"]
    assert [(message["role"], message["content"]) for message in messages] == [
        ("user", prompt),
        ("assistant", answer),
    ]
