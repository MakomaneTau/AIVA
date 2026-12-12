
from abc import ABC, abstractmethod
from typing import Any


class BaseTool(ABC):
    """
    Base class for all AIVA tools.

    Every tool must have:
    - A unique name
    - A description
    - An input schema
    - An execute method
    """

    name: str
    description: str
    input_schema: dict[str, Any] = {}
    requires_confirmation: bool = False

    def approval_details(self, arguments: dict[str, Any]) -> dict[str, str] | None:
        """Describe the exact action a client can ask the user to approve."""
        return None

    @abstractmethod
    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """
        Execute the tool and return a structured result.
        """
        raise NotImplementedError
