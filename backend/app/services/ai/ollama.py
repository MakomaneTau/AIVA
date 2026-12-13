import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

import anyio
import httpx

from app.core.chat_errors import AI_INCOMPLETE, IncompleteAIResponse
from app.core.config import CHAT_CONTEXT_TOKENS, CHAT_REPLY_TOKENS, OLLAMA_URL, OLLAMA_MODEL
from app.core.timings import record_provider_inference


class InvalidInventory(ValueError):
    pass


class OllamaService:

    def __init__(self):
        self.base_url = OLLAMA_URL.rstrip("/")
        self.model = OLLAMA_MODEL

    async def model_inventory(self, timeout: float) -> set[str]:
        """Read the installed model list without loading or pulling a model."""
        with anyio.fail_after(timeout):
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                async with client.stream("GET", f"{self.base_url}/api/tags") as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(body) + len(chunk) > 256 * 1024:
                            raise InvalidInventory("The model inventory exceeds the probe size limit.")
                        body.extend(chunk)
        try:
            data = json.loads(body)
            model_rows = data.get("models") if isinstance(data, dict) else None
            if not isinstance(model_rows, list):
                raise ValueError
            names = set()
            for row in model_rows:
                name = (row.get("name") or row.get("model")) if isinstance(row, dict) else None
                if not isinstance(name, str) or not name.strip():
                    raise ValueError
                names.add(name)
        except ValueError:
            raise InvalidInventory("The model inventory could not be read.") from None
        return names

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

        if not isinstance(data, dict) or "error" in data:
            raise RuntimeError("Ollama could not complete the chat request.")

        message = data.get("message")

        if not isinstance(message, dict):
            raise RuntimeError("Ollama returned an invalid chat response.")

        record_provider_inference(data)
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
                        raise RuntimeError("Ollama could not complete the chat request.")

                    message = data.get("message")
                    done = data.get("done") is True
                    if done:
                        record_provider_inference(data)
                    if isinstance(message, dict):
                        yield message
                    elif message is not None or not done:
                        raise RuntimeError("Ollama returned an invalid chat stream.")

                    if done:
                        return

        raise IncompleteAIResponse(AI_INCOMPLETE)
