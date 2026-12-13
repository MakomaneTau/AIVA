
from datetime import datetime
import platform

import psutil

from app.services.tools.base import BaseTool


class CurrentDateTimeTool(BaseTool):
    name = "get_current_datetime"
    description = (
        "Returns the computer's current local date, time and timezone."
    )
    input_schema = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    def execute(self, arguments: dict) -> dict:
        now = datetime.now().astimezone()

        return {
            "datetime": now.isoformat(),
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "timezone": str(now.tzinfo),
            "day": now.strftime("%A"),
        }


class SystemInfoTool(BaseTool):
    name = "get_system_info"
    description = (
        "Returns basic information about the computer's operating system, "
        "processor, memory and disk usage."
    )
    input_schema = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    def execute(self, arguments: dict) -> dict:
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage("/")

        return {
            "operating_system": platform.system(),
            "os_release": platform.release(),
            "architecture": platform.machine(),
            "processor": platform.processor() or "Unknown",
            "logical_cpu_cores": psutil.cpu_count(logical=True),
            "physical_cpu_cores": psutil.cpu_count(logical=False),
            "memory": {
                "total_gb": round(memory.total / (1024 ** 3), 2),
                "available_gb": round(memory.available / (1024 ** 3), 2),
                "used_percent": memory.percent,
            },
            "disk": {
                "total_gb": round(disk.total / (1024 ** 3), 2),
                "free_gb": round(disk.free / (1024 ** 3), 2),
                "used_percent": disk.percent,
            },
        }


class BatteryStatusTool(BaseTool):
    name = "get_battery_status"
    description = (
        "Returns battery percentage, charging status and estimated "
        "remaining battery time when supported."
    )
    input_schema = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    def execute(self, arguments: dict) -> dict:
        lookup = getattr(psutil, "sensors_battery", None)
        try:
            battery = lookup() if lookup is not None else None
        except (OSError, NotImplementedError, psutil.AccessDenied):
            battery = None

        if battery is None:
            return {
                "available": False,
                "message": (
                    "Battery information is unavailable on this device."
                ),
            }

        seconds_left = battery.secsleft

        if seconds_left in (
            psutil.POWER_TIME_UNKNOWN,
            psutil.POWER_TIME_UNLIMITED,
        ):
            estimated_time = None
        else:
            estimated_time = seconds_left

        return {
            "available": True,
            "percentage": round(battery.percent, 1),
            "plugged_in": battery.power_plugged,
            "estimated_seconds_remaining": estimated_time,
        }
