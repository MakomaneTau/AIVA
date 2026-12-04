import json
from typing import Any

import httpx

from app.core.config import OLLAMA_URL, OLLAMA_MODEL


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

    async def generate_stream(self, messages: list[dict]):

        url = f"{self.base_url}/api/chat"

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
        }

        async with httpx.AsyncClient(timeout=180.0) as client:

            async with client.stream(
                "POST",
                url,
                json=payload,
            ) as response:

                response.raise_for_status()

                async for line in response.aiter_lines():

                    if not line:
                        continue

                    data = json.loads(line)

                    if "error" in data:
                        raise RuntimeError(data["error"])

                    content = data.get("message", {}).get("content", "")

                    if content:
                        yield content
