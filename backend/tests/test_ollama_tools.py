from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.ai.ollama import OllamaService


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def mock_post():
    post = AsyncMock()
    with patch("app.services.ai.ollama.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = post
        yield post


def ollama_response(payload):
    return httpx.Response(
        200,
        json=payload,
        request=httpx.Request("POST", "http://ollama.test/api/chat"),
    )


async def test_generate_response_with_tools(mock_post):
    expected_message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "function": {
                    "name": "list_directory",
                    "arguments": {"path": "."},
                }
            }
        ],
    }

    service = OllamaService()
    mock_post.return_value = ollama_response({"message": expected_message})

    result = await service.generate_response_with_tools(
        messages=[{"role": "user", "content": "List my files"}],
        tools=[{"type": "function", "function": {"name": "list_directory"}}],
    )

    assert result == expected_message


async def test_generate_response_with_tools_sends_tool_definitions(mock_post):
    service = OllamaService()
    mock_post.return_value = ollama_response(
        {"message": {"role": "assistant", "content": "Done"}}
    )
    tools = [{"type": "function", "function": {"name": "list_directory"}}]

    await service.generate_response_with_tools(
        messages=[{"role": "user", "content": "List files"}],
        tools=tools,
    )

    payload = mock_post.await_args.kwargs["json"]

    assert payload["tools"] == tools
    assert payload["stream"] is False


async def test_generate_response_with_tools_handles_missing_message(mock_post):
    service = OllamaService()
    mock_post.return_value = ollama_response({})

    with pytest.raises(RuntimeError, match="invalid chat response"):
        await service.generate_response_with_tools([], [])


@pytest.mark.parametrize(
    "message",
    [{"role": "assistant"}, {"role": "assistant", "content": None}],
    ids=["missing", "null"],
)
async def test_generate_response_rejects_invalid_content(mock_post, message):
    service = OllamaService()
    mock_post.return_value = ollama_response({"message": message})

    with pytest.raises(RuntimeError, match="without text content"):
        await service.generate_response([])
