
from copy import deepcopy
from typing import Any

from app.services.tools.registry import ToolRegistry


def convert_registry_to_ollama_tools(
    registry: ToolRegistry,
) -> list[dict[str, Any]]:
    """
    Convert AIVA's registered tools into Ollama-compatible
    function definitions.
    """

    registered_tools = registry.list_tools()
    ollama_tools = []

    for tool in registered_tools:
        name = tool.get("name")
        description = tool.get("description", "")
        parameters = deepcopy(tool.get("input_schema") or {})

        if not name:
            raise ValueError("Every registered tool must have a name.")

        # Ollama function parameters must describe an object.
        if not parameters:
            parameters = {
                "type": "object",
                "properties": {},
                "required": [],
            }

        if parameters.get("type") != "object":
            raise ValueError(
                f"Tool '{name}' must have an object input schema."
            )

        parameters.setdefault("properties", {})
        parameters.setdefault("required", [])

        ollama_tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            }
        )

    return ollama_tools
