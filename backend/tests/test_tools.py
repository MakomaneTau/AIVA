
from app.services.tools import BaseTool, ToolRegistry, ToolExecutor


class DummyTool(BaseTool):
    name = "dummy_tool"
    description = "A tool used for testing."
    input_schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string"}
        },
        "required": ["message"],
    }

    def execute(self, arguments):
        return {"message": arguments["message"]}


class ProtectedTool(BaseTool):
    name = "protected_tool"
    description = "A tool requiring confirmation."
    requires_confirmation = True

    def execute(self, arguments):
        return {"status": "executed"}


def test_register_and_find_tool():
    registry = ToolRegistry()
    tool = DummyTool()

    registry.register(tool)

    assert registry.has_tool("dummy_tool")
    assert registry.get("dummy_tool") is tool


def test_list_registered_tools():
    registry = ToolRegistry()
    registry.register(DummyTool())

    tools = registry.list_tools()

    assert len(tools) == 1
    assert tools[0]["name"] == "dummy_tool"


def test_execute_tool():
    registry = ToolRegistry()
    registry.register(DummyTool())

    executor = ToolExecutor(registry)

    result = executor.execute(
        "dummy_tool",
        {"message": "Hello AIVA"}
    )

    assert result["success"] is True
    assert result["result"]["message"] == "Hello AIVA"


def test_unknown_tool():
    registry = ToolRegistry()
    executor = ToolExecutor(registry)

    result = executor.execute("missing_tool", {})

    assert result["success"] is False


def test_confirmation_required():
    registry = ToolRegistry()
    registry.register(ProtectedTool())

    executor = ToolExecutor(registry)

    result = executor.execute("protected_tool", {})

    assert result["success"] is False
    assert result["requires_confirmation"] is True


def test_confirmed_execution():
    registry = ToolRegistry()
    registry.register(ProtectedTool())

    executor = ToolExecutor(registry)

    result = executor.execute(
        "protected_tool",
        {},
        confirmed=True
    )

    assert result["success"] is True


def test_list_tools_returns_independent_schemas():
    registry = ToolRegistry()
    tool = DummyTool()
    registry.register(tool)

    tools = registry.list_tools()

    # Modify the returned schema.
    tools[0]["input_schema"]["properties"]["test"] = {
        "type": "string"
    }

    assert "test" not in tool.input_schema["properties"]


def test_executor_rejects_missing_required_arguments():
    registry = ToolRegistry()
    registry.register(DummyTool())

    executor = ToolExecutor(registry)

    result = executor.execute(
        "dummy_tool",
        {},
    )

    assert result["success"] is False
    assert "'message' is a required property" in result["error"]


def test_executor_rejects_invalid_argument_types():
    registry = ToolRegistry()
    registry.register(DummyTool())

    executor = ToolExecutor(registry)

    result = executor.execute(
        "dummy_tool",
        {"message": 123},
    )

    assert result["success"] is False
    assert "'message': 123 is not of type 'string'" in result["error"]
