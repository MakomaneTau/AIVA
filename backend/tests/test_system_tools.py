
from app.services.tools.system_tools import (
    CurrentDateTimeTool,
    SystemInfoTool,
    BatteryStatusTool,
)


def test_current_datetime_tool():
    tool = CurrentDateTimeTool()

    result = tool.execute({})

    assert "datetime" in result
    assert "date" in result
    assert "time" in result
    assert "timezone" in result
    assert "day" in result


def test_system_info_tool():
    tool = SystemInfoTool()

    result = tool.execute({})

    assert "operating_system" in result
    assert "architecture" in result
    assert "logical_cpu_cores" in result
    assert "memory" in result
    assert "disk" in result

    assert result["memory"]["total_gb"] > 0
    assert result["disk"]["total_gb"] > 0


def test_battery_tool_returns_valid_result():
    tool = BatteryStatusTool()

    result = tool.execute({})

    assert "available" in result

    if result["available"]:
        assert "percentage" in result
        assert "plugged_in" in result
    else:
        assert "message" in result
