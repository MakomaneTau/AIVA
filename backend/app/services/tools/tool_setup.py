from app.services.tools.application_tools import ApplicationLauncherTool
from app.services.tools.executor import ToolExecutor
from app.services.tools.registry import ToolRegistry
from app.services.tools.system_tools import (
    CurrentDateTimeTool,
    SystemInfoTool,
    BatteryStatusTool,
)
from app.services.tools.file_system_tools import (
    ListDirectoryTool,
    SearchFilesTool,
    ReadTextFileTool,
    CreateFileTool,
    EditFileTool,
    DeleteFileTool,
    CreateFolderTool,
    MoveFileTool,
)


BUILTIN_TOOLS = (
    CurrentDateTimeTool, SystemInfoTool, BatteryStatusTool, ApplicationLauncherTool,
    ListDirectoryTool, SearchFilesTool, ReadTextFileTool, CreateFileTool,
    EditFileTool, DeleteFileTool, CreateFolderTool, MoveFileTool,
)
EXPECTED_TOOL_NAMES = frozenset(tool.name for tool in BUILTIN_TOOLS)


def create_tool_executor() -> ToolExecutor:
    registry = ToolRegistry()
    for tool in BUILTIN_TOOLS:
        registry.register(tool())
    return ToolExecutor(registry)
