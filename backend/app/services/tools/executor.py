
from typing import Any

from app.core.timings import measure
from app.services.tools.registry import ToolRegistry
from app.services.tools.validator import ToolArgumentValidator


class ToolExecutor:
    def __init__(self, registry: ToolRegistry):
        self.registry = registry

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        confirmed: bool = False,
    ) -> dict[str, Any]:

        tool = self.registry.get(tool_name)

        if tool is None:
            return {
                "success": False,
                "error": f"Unknown tool: {tool_name}",
            }

        if not isinstance(arguments, dict):
            return {
                "success": False,
                "tool": tool_name,
                "error": "Tool arguments must be an object.",
            }

        # Validate arguments before requesting permission or executing.
        try:
            ToolArgumentValidator.validate(
                tool.input_schema,
                arguments,
            )

        except ValueError as error:
            return {
                "success": False,
                "tool": tool_name,
                "error": str(error),
            }

        # Enforce confirmation requirements.
        if tool.requires_confirmation and not confirmed:
            return {
                "success": False,
                "tool": tool_name,
                "requires_confirmation": True,
                "message": (
                    f"Confirmation required before running {tool_name}."
                ),
            }

        # Execute the tool.
        try:
            with measure("tool"):
                result = tool.execute(arguments)

            return {
                "success": True,
                "tool": tool_name,
                "result": result,
            }

        except (ValueError, TypeError) as error:
            return {
                "success": False,
                "tool": tool_name,
                "error": str(error),
            }

        except Exception:
            return {
                "success": False,
                "tool": tool_name,
                "error": (
                    "An unexpected error occurred while executing the tool."
                ),
            }
