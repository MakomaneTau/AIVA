from app.services.tools.registry import ToolRegistry
from app.services.tools.executor import ToolExecutor

from app.services.tools.system_tools import (
    CurrentDateTimeTool,
    SystemInfoTool,
    BatteryStatusTool,
)


def create_tool_executor() -> ToolExecutor:
    registry = ToolRegistry()

    registry.register(CurrentDateTimeTool())
    registry.register(SystemInfoTool())
    registry.register(BatteryStatusTool())

    return ToolExecutor(registry)
