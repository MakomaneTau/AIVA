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


def create_tool_executor() -> ToolExecutor:
    registry = ToolRegistry()

    # System tools
    registry.register(CurrentDateTimeTool())
    registry.register(SystemInfoTool())
    registry.register(BatteryStatusTool())

    # Application tools
    registry.register(ApplicationLauncherTool())

    # File system tools
    registry.register(ListDirectoryTool())
    registry.register(SearchFilesTool())
    registry.register(ReadTextFileTool())
    registry.register(CreateFileTool())
    registry.register(EditFileTool())
    registry.register(DeleteFileTool())
    registry.register(CreateFolderTool())
    registry.register(MoveFileTool())

    return ToolExecutor(registry)
