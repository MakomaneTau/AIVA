from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.conversation import ConversationService

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_service():
    service = ConversationService()

    service.ai = MagicMock()
    service.ai.generate_response_with_tools = AsyncMock()

    service.tool_executor = MagicMock()
    service.approvals = MagicMock()
    service.tool_executor.registry.get.return_value = SimpleNamespace(
        requires_confirmation=False
    )

    service.tool_executor.execute.return_value = {
        "success": True,
        "result": "Example result",
    }

    service.ollama_tools = [
        {
            "type": "function",
            "function": {
                "name": "list_directory",
                "description": "List files in a directory",
            },
        }
    ]

    return service


def make_tool_call(name="list_directory", arguments=None):
    if arguments is None:
        arguments = {"path": "."}

    return {
        "function": {
            "name": name,
            "arguments": arguments,
        }
    }


async def test_normal_response_without_tool_calls():
    service = make_service()

    service.ai.generate_response_with_tools.return_value = {
        "role": "assistant",
        "content": "Hello! How can I help?",
    }

    result = await service._generate_with_tools([
        {"role": "user", "content": "Hello"}
    ], "test-session")

    assert result == "Hello! How can I help?"
    service.tool_executor.execute.assert_not_called()


async def test_executes_tool_and_returns_result_to_model():
    service = make_service()

    service.ai.generate_response_with_tools.side_effect = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [make_tool_call()],
        },
        {
            "role": "assistant",
            "content": "I found the requested files.",
        },
    ]

    messages = [{"role": "user", "content": "List my files"}]

    result = await service._generate_with_tools(messages, "test-session")

    assert result == "I found the requested files."

    service.tool_executor.execute.assert_called_once_with(
        tool_name="list_directory",
        arguments={"path": "."},
    )

    assert any(
        message["role"] == "tool"
        for message in messages
    )


async def test_handles_json_string_arguments():
    service = make_service()

    service.ai.generate_response_with_tools.side_effect = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                make_tool_call(
                    arguments='{"path": "."}'
                )
            ],
        },
        {
            "role": "assistant",
            "content": "Directory listed.",
        },
    ]

    result = await service._generate_with_tools([
        {"role": "user", "content": "List files"}
    ], "test-session")

    assert result == "Directory listed."

    service.tool_executor.execute.assert_called_once_with(
        tool_name="list_directory",
        arguments={"path": "."},
    )


async def test_rejects_malformed_tool_arguments():
    service = make_service()

    service.ai.generate_response_with_tools.side_effect = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                make_tool_call(arguments="{invalid json")
            ],
        },
        {
            "role": "assistant",
            "content": "The tool request was invalid.",
        },
    ]

    result = await service._generate_with_tools([
        {"role": "user", "content": "List files"}
    ], "test-session")

    assert result == "The tool request was invalid."

    service.tool_executor.execute.assert_not_called()


async def test_confirmation_required_tool_is_not_executed():
    service = make_service()
    service.approvals.prepare.return_value = None

    service.tool_executor.registry.get.return_value = SimpleNamespace(
        requires_confirmation=True
    )

    service.ai.generate_response_with_tools.return_value = {
        "role": "assistant",
        "content": "",
        "tool_calls": [make_tool_call()],
    }

    result = await service._generate_with_tools([
        {"role": "user", "content": "Do something"}
    ], "test-session")

    assert "confirmation" in result.lower()
    service.approvals.prepare.assert_called_once_with("test-session", "list_directory", {"path": "."}, previous=())
    service.tool_executor.execute.assert_not_called()


async def test_stops_after_maximum_tool_iterations():
    service = make_service()

    service.ai.generate_response_with_tools.side_effect = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [make_tool_call()],
        }
        for _ in range(service.max_tool_iterations)
    ]

    result = await service._generate_with_tools([
        {"role": "user", "content": "Keep listing"}
    ], "test-session")

    assert "maximum number" in result.lower()

    assert (
        service.ai.generate_response_with_tools.await_count
        == service.max_tool_iterations
    )
