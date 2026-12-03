from app.services.tools.application_tools import ApplicationLauncherTool
from app.services.tools.executor import ToolExecutor
from app.services.tools.registry import ToolRegistry
from app.services.tools.system_tools import (
    CurrentDateTimeTool,
    SystemInfoTool,
    BatteryStatusTool,
)


def create_tool_executor() -> ToolExecutor:
    registry = ToolRegistry()

    # System tools
    registry.register(CurrentDateTimeTool())
    registry.register(SystemInfoTool())
    registry.register(BatteryStatusTool())

    # Application tools
    registry.register(ApplicationLauncherTool())

    return ToolExecutor(registry)
