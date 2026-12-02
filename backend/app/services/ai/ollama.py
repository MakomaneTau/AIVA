import httpx 
import json

from app.core.config import OLLAMA_URL, OLLAMA_MODEL

class OllamaService:

    def __init__(self):
        self.base_url = OLLAMA_URL
        self.model = OLLAMA_MODEL

    async def generate_response(self, messages: list[dict]) -> str:
        url = f"{self.base_url}/api/chat"

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False
        }

        async with httpx.AsyncClient(timeout=180.0) as client:

            response = await client.post(
                url,
                json=payload
            )

            response.raise_for_status()

            data = response.json()

            return data["message"]["content"]

    async def generate_stream(self, messages: list[dict]):

        url = f"{self.base_url}/api/chat"

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True
        }

        async with httpx.AsyncClient(timeout=180.0) as client:

            async with client.stream(
                "POST",
                url,
                json=payload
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
