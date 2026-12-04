
import pytest

from app.services.tools.base import BaseTool
from app.services.tools.registry import ToolRegistry
from app.services.ai.tool_schema import (
    convert_registry_to_ollama_tools,
)


class ListDirectoryTool(BaseTool):
    name = "list_directory"
    description = "List files in AIVA's workspace."

    input_schema = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    def execute(self, arguments):
        return {"entries": []}


class CreateFolderTool(BaseTool):
    name = "create_folder"
    description = "Create a folder in AIVA's workspace."

    input_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Folder path",
            }
        },
        "required": ["path"],
    }

    requires_confirmation = True

    def execute(self, arguments):
        return {"status": "created"}


def create_test_registry():
    registry = ToolRegistry()
    registry.register(ListDirectoryTool())
    registry.register(CreateFolderTool())
    return registry


def test_converts_registered_tools():
    registry = create_test_registry()

    tools = convert_registry_to_ollama_tools(registry)

    assert len(tools) == 2

    assert tools[0]["type"] == "function"
    assert tools[0]["function"]["name"] == "list_directory"


def test_preserves_input_schema():
    registry = create_test_registry()

    tools = convert_registry_to_ollama_tools(registry)

    create_folder = tools[1]["function"]

    assert create_folder["parameters"]["type"] == "object"
    assert "path" in create_folder["parameters"]["properties"]
    assert "path" in create_folder["parameters"]["required"]


def test_confirmation_flag_is_not_exposed():
    registry = create_test_registry()

    tools = convert_registry_to_ollama_tools(registry)

    create_folder = tools[1]["function"]

    assert "requires_confirmation" not in create_folder


def test_does_not_modify_original_schema():
    registry = create_test_registry()

    original = CreateFolderTool.input_schema.copy()

    convert_registry_to_ollama_tools(registry)

    assert CreateFolderTool.input_schema == original


def test_registry_returns_independent_schemas():
    registry = create_test_registry()

    tools = registry.list_tools()

    # Modify a nested property in the returned schema.
    tools[1]["input_schema"]["properties"]["path"]["type"] = "integer"

    # The registered tool's schema must remain unchanged.
    registered_tool = registry.get("create_folder")

    assert registered_tool.input_schema["properties"]["path"]["type"] == "string"
