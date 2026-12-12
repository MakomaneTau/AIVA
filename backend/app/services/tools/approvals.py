import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.database.connection import get_db_connection
from app.schemas.approval import ApprovalDecision, ToolApproval
from app.services.tools.executor import ToolExecutor
from app.services.tools.validator import ToolArgumentValidator


APPROVAL_TTL = timedelta(minutes=5)


class ToolApprovalService:
    def __init__(self, executor: ToolExecutor):
        self.executor = executor

    def prepare(self, session_id: str, tool_name: str, arguments: dict) -> ToolApproval | None:
        tool = self.executor.registry.get(tool_name)
        if tool is None or not tool.requires_confirmation:
            return None

        ToolArgumentValidator.validate(tool.input_schema, arguments)
        details = tool.approval_details(arguments)
        if details is None:
            return None

        now = datetime.now(timezone.utc)
        return ToolApproval(
            approval_id=str(uuid4()),
            session_id=session_id,
            tool_name=tool_name,
            arguments=arguments,
            action_details=details,
            created_at=now,
            expires_at=now + APPROVAL_TTL,
            status="pending",
        )

    @staticmethod
    def save(connection: sqlite3.Connection, approval: ToolApproval) -> None:
        connection.execute(
            """
            INSERT INTO tool_approvals (
                approval_id, session_id, tool_name, arguments, action_details,
                created_at, expires_at, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                approval.approval_id, approval.session_id, approval.tool_name,
                json.dumps(approval.arguments), json.dumps(approval.action_details),
                approval.created_at.isoformat(), approval.expires_at.isoformat(),
            ),
        )

    def decide(self, session_id: str, approval_id: str, decision: ApprovalDecision) -> ToolApproval:
        with get_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT approval.*
                FROM tool_approvals AS approval
                JOIN conversations ON conversations.id = approval.session_id
                WHERE approval.approval_id = ? AND approval.session_id = ?
                """,
                (approval_id, session_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Approval not found")

            data = dict(row)
            for field in ("arguments", "action_details", "result"):
                if data[field] is not None:
                    data[field] = json.loads(data[field])
            approval = ToolApproval.model_validate(data)
            if approval.status != "pending":
                return approval

            now = datetime.now(timezone.utc)
            if approval.expires_at <= now:
                status, recorded_decision, decided_at = "expired", None, None
            else:
                status = "executing" if decision == "approve" else "rejected"
                recorded_decision, decided_at = decision, now

            connection.execute(
                """
                UPDATE tool_approvals SET status = ?, decision = ?, decided_at = ?
                WHERE approval_id = ?
                """,
                (status, recorded_decision, decided_at.isoformat() if decided_at else None, approval_id),
            )
            approval.status = status
            approval.decision = recorded_decision
            approval.decided_at = decided_at

        if approval.status != "executing":
            return approval

        # The claim is committed before the side effect. A crash leaves an
        # executing row with no result, so future decisions cannot replay it.
        result = self._execute(approval)
        approval.status = "succeeded" if result["success"] else "failed"
        approval.result = result
        with get_db_connection() as connection:
            connection.execute(
                """
                UPDATE tool_approvals SET status = ?, result = ?
                WHERE approval_id = ? AND status = 'executing'
                """,
                (approval.status, json.dumps(result, ensure_ascii=False), approval_id),
            )
        return approval

    def _execute(self, approval: ToolApproval) -> dict:
        tool = self.executor.registry.get(approval.tool_name)
        try:
            if (tool is None or not tool.requires_confirmation
                    or tool.approval_details(approval.arguments) != approval.action_details):
                raise ValueError("The action details changed after the request was created.")
        except (ValueError, OSError, RuntimeError) as error:
            return {"success": False, "tool": approval.tool_name, "error": str(error)}

        return self.executor.execute(
            tool_name=approval.tool_name, arguments=approval.arguments, confirmed=True,
        )
