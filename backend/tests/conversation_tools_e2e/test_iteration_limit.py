from app.api import routes

from .helpers import post_chat, tool_reply


def test_chat_stops_at_tool_iteration_limit(chat_client, fake_ollama, execute_tool):
    limit = routes.conversation_service.max_tool_iterations
    tool_request = tool_reply(("list_directory", {"path": "."}))
    requests = fake_ollama(*([tool_request] * (limit + 1)))

    result = post_chat(chat_client, "Keep listing my files.")

    assert "maximum number of tool-calling steps" in result["response"].lower()
    assert len(requests) == limit
    assert execute_tool.call_count == limit
