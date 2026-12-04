import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

import httpx

from app.core.config import CHAT_CONTEXT_TOKENS, CHAT_REPLY_TOKENS, OLLAMA_URL, OLLAMA_MODEL


class OllamaService:

    def __init__(self):
        self.base_url = OLLAMA_URL.rstrip("/")
        self.model = OLLAMA_MODEL

    async def _send_chat_request(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> dict[str, Any]:

        url = f"{self.base_url}/api/chat"

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"num_ctx": CHAT_CONTEXT_TOKENS, "num_predict": CHAT_REPLY_TOKENS},
        }

        if tools:
            payload["tools"] = tools

        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()

            data = response.json()

        if "error" in data:
            raise RuntimeError(data["error"])

        message = data.get("message")

        if not isinstance(message, dict):
            raise RuntimeError("Ollama returned an invalid chat response.")

        return message

    async def generate_response(self, messages: list[dict]) -> str:
        message = await self._send_chat_request(messages)
        content = message.get("content")

        if not isinstance(content, str):
            raise RuntimeError("Ollama returned a chat response without text content.")

        return content

    async def generate_response_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> dict[str, Any]:
        """
        Generate an Ollama response with optional function calls.

        Returns the complete assistant message so the conversation
        service can inspect tool_calls as well as normal text.
        """
        return await self._send_chat_request(
            messages=messages,
            tools=tools,
        )

    async def generate_stream(self, messages: list[dict]) -> AsyncGenerator[str, None]:
        async with aclosing(self.generate_stream_with_tools(messages, [])) as stream:
            async for message in stream:
                content = message.get("content")
                if isinstance(content, str) and content:
                    yield content

    async def generate_stream_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Stream Ollama's assistant message fragments, including tool calls."""

        url = f"{self.base_url}/api/chat"

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "options": {"num_ctx": CHAT_CONTEXT_TOKENS, "num_predict": CHAT_REPLY_TOKENS},
        }
        if tools:
            payload["tools"] = tools

        async with httpx.AsyncClient(timeout=180.0) as client:
            async with client.stream("POST", url, json=payload) as response:
                response.raise_for_status()

                async for line in response.aiter_lines():
                    if not line.strip():
                        continue

                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError as error:
                        raise RuntimeError("Ollama returned an invalid chat stream.") from error

                    if not isinstance(data, dict):
                        raise RuntimeError("Ollama returned an invalid chat stream.")

                    if "error" in data:
                        raise RuntimeError(data["error"])

                    message = data.get("message")
                    done = data.get("done") is True
                    if isinstance(message, dict):
                        yield message
                    elif message is not None or not done:
                        raise RuntimeError("Ollama returned an invalid chat stream.")

                    if done:
                        return

        raise RuntimeError("Ollama ended the chat stream before it completed.")
