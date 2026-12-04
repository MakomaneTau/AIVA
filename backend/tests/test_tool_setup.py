
from app.services.tools.tool_setup import create_tool_executor


def test_builtin_tools_are_registered():
    executor = create_tool_executor()

    assert executor.registry.has_tool("get_current_datetime")
    assert executor.registry.has_tool("get_system_info")
    assert executor.registry.has_tool("get_battery_status")


def test_datetime_tool_execution():
    executor = create_tool_executor()

    result = executor.execute("get_current_datetime", {})

    assert result["success"] is True
    assert "datetime" in result["result"]


def test_system_info_tool_execution():
    executor = create_tool_executor()

    result = executor.execute("get_system_info", {})

    assert result["success"] is True
    assert "operating_system" in result["result"]


def test_file_tools_registered():
    executor = create_tool_executor()

    assert executor.registry.has_tool("list_directory")
    assert executor.registry.has_tool("search_files")
    assert executor.registry.has_tool("read_text_file")
    assert executor.registry.has_tool("create_folder")
    assert executor.registry.has_tool("move_file")


def test_builtin_tool_listing_returns_independent_schemas():
    registry = create_tool_executor().registry
    listed_tool = next(
        tool for tool in registry.list_tools() if tool["name"] == "read_text_file"
    )

    listed_tool["input_schema"]["properties"]["path"]["type"] = "integer"

    registered_tool = registry.get("read_text_file")
    assert registered_tool.input_schema["properties"]["path"]["type"] == "string"
