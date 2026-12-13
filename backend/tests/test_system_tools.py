
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.tools import system_tools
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


@pytest.mark.parametrize("plugged_in,reading,estimate", [
    (True, 1800, 1800),
    (False, 900, 900),
    (False, "POWER_TIME_UNKNOWN", None),
    (True, "POWER_TIME_UNLIMITED", None),
])
def test_battery_tool_returns_valid_result(monkeypatch, plugged_in, reading, estimate):
    seconds = getattr(system_tools.psutil, reading) if isinstance(reading, str) else reading
    lookup = Mock(return_value=SimpleNamespace(percent=81.23, power_plugged=plugged_in, secsleft=seconds))
    monkeypatch.setattr(system_tools.psutil, "sensors_battery", lookup, raising=False)

    assert BatteryStatusTool().execute({}) == {
        "available": True,
        "percentage": 81.2,
        "plugged_in": plugged_in,
        "estimated_seconds_remaining": estimate,
    }
    lookup.assert_called_once_with()


@pytest.mark.parametrize("reading", [
    None, FileNotFoundError("missing system path"), PermissionError("denied"),
    system_tools.psutil.AccessDenied(), NotImplementedError("unsupported"), "missing API",
], ids=["no-battery", "missing-path", "permission", "psutil-denied", "unsupported", "missing-api"])
def test_battery_tool_reports_unavailable(monkeypatch, reading):
    if reading == "missing API":
        monkeypatch.delattr(system_tools.psutil, "sensors_battery", raising=False)
    else:
        lookup = Mock(return_value=None) if reading is None else Mock(side_effect=reading)
        monkeypatch.setattr(system_tools.psutil, "sensors_battery", lookup, raising=False)
    assert BatteryStatusTool().execute({}) == {
        "available": False, "message": "Battery information is unavailable on this device.",
    }


def test_battery_tool_propagates_programming_errors(monkeypatch):
    monkeypatch.setattr(system_tools.psutil, "sensors_battery", Mock(side_effect=AttributeError("bug")), raising=False)
    with pytest.raises(AttributeError, match="bug"):
        BatteryStatusTool().execute({})
