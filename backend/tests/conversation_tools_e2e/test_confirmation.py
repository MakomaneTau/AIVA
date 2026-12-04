from .helpers import post_chat, tool_reply


def test_chat_blocks_entire_batch_when_confirmation_is_required(
    chat_client, fake_ollama, workspace, execute_tool
):
    requests = fake_ollama(
        tool_reply(
            ("list_directory", {"path": "."}),
            ("create_folder", {"path": "reports"}),
        )
    )

    result = post_chat(chat_client, "List my files and create a reports folder.")

    assert "confirmation" in result["response"].lower()
    assert "create_folder" in result["response"]
    assert len(requests) == 1
    execute_tool.assert_not_called()
    assert not (workspace / "reports").exists()
