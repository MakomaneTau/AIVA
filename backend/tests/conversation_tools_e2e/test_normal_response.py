from .helpers import assistant_reply, post_chat


def test_chat_returns_normal_response(chat_client, fake_ollama, execute_tool):
    requests = fake_ollama(assistant_reply("Hello! How can I help?"))

    result = post_chat(chat_client, "Hello")

    assert result["response"] == "Hello! How can I help?"
    assert len(requests) == 1
    assert requests[0]["messages"][-1] == {"role": "user", "content": "Hello"}
    assert any(
        tool["function"]["name"] == "list_directory" for tool in requests[0]["tools"]
    )
    execute_tool.assert_not_called()
