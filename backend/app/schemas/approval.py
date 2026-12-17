from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


ApprovalDecision = Literal["approve", "reject"]
ApprovalStatus = Literal["pending", "executing", "succeeded", "failed", "rejected", "expired"]


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ApprovalDecision


class ToolAction(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    action_details: dict[str, str]


class ToolApproval(ToolAction):
    approval_id: str
    session_id: str
    created_at: datetime
    expires_at: datetime
    status: ApprovalStatus
    decision: ApprovalDecision | None = None
    decided_at: datetime | None = None
    result: dict[str, Any] | None = None

    def prompt(self) -> str:
        previous = self.action_details.get("previous_status")
        prefix = f"The earlier request was {previous}. " if previous else ""
        return prefix + self.action_details["prompt"]

    def actions(self) -> list[ToolAction]:
        if self.tool_name == "batch":
            return [ToolAction.model_validate(item) for item in self.arguments["actions"]]
        return [self]
