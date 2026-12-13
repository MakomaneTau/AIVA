import json
from functools import partial
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.core.config import CHAT_CONTEXT_TOKENS, CHAT_REPLY_TOKENS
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
    assert payload["options"] == {"num_ctx": CHAT_CONTEXT_TOKENS, "num_predict": CHAT_REPLY_TOKENS}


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


@pytest.fixture
def mock_stream(monkeypatch):
    client = httpx.AsyncClient

    def set_chunks(*chunks):
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, text="\n".join(json.dumps(chunk) for chunk in chunks))

        monkeypatch.setattr(httpx, "AsyncClient", partial(client, transport=httpx.MockTransport(respond)))
        return requests

    return set_chunks


async def test_generate_stream_with_tools_sends_tools_and_preserves_message_fields(mock_stream):
    tools = [{"type": "function", "function": {"name": "list_directory"}}]
    messages = [{"role": "user", "content": "List my files"}]
    thinking = {"role": "assistant", "content": "", "thinking": "Check the directory."}
    tool_call = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "list_directory", "arguments": {"path": "."}}}],
    }
    requests = mock_stream(
        {"message": thinking, "done": False},
        {"message": tool_call, "done": False},
        {"done": True},
    )

    service = OllamaService()
    fragments = [fragment async for fragment in service.generate_stream_with_tools(messages, tools)]

    assert fragments == [thinking, tool_call]
    assert requests == [{
        "model": service.model, "messages": messages, "tools": tools, "stream": True,
        "options": {"num_ctx": CHAT_CONTEXT_TOKENS, "num_predict": CHAT_REPLY_TOKENS},
    }]


async def test_generate_stream_yields_only_text_without_tools(mock_stream):
    requests = mock_stream(
        {"message": {"content": "", "thinking": "Consider it."}, "done": False},
        {"message": {"content": "First "}, "done": False},
        {"message": {"content": "second"}, "done": True},
    )

    assert [token async for token in OllamaService().generate_stream([])] == ["First ", "second"]
    assert "tools" not in requests[0]


@pytest.mark.parametrize(
    "ending,error",
    [([], "ended the chat stream before it completed"),
     ([{"error": "PRIVATE-CREDENTIAL"}], "Ollama could not complete the chat request.")],
    ids=["truncated", "upstream-error"],
)
async def test_generate_stream_rejects_incomplete_response(mock_stream, ending, error):
    mock_stream({"message": {"content": "Partial"}, "done": False}, *ending)

    with pytest.raises(RuntimeError, match=error):
        async for _ in OllamaService().generate_stream_with_tools([], []):
            pass
