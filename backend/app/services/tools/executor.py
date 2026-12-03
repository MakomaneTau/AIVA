
from typing import Any
from app.services.tools.registry import ToolRegistry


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
                "error": "Tool arguments must be an object.",
            }

        if tool.requires_confirmation and not confirmed:
            return {
                "success": False,
                "requires_confirmation": True,
                "message": (
                    f"Confirmation required before running {tool_name}."
                ),
            }

        try:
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
            # Keep internal exception details out of user-facing responses.
            return {
                "success": False,
                "tool": tool_name,
                "error": "An unexpected error occurred while executing the tool.",
            }
