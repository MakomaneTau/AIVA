import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from app.core.timings import get_timings
from app.database.connection import get_db_connection, insert_messages
from app.schemas.approval import ApprovalDecision, ToolAction, ToolApproval
from app.services.tools.executor import ToolExecutor
from app.services.tools.file_system_tools import CreateFileTool, MoveFileTool, resolve_move
from app.services.tools.validator import ToolArgumentValidator


APPROVAL_TTL = timedelta(minutes=5)


class ToolApprovalService:
    def __init__(self, executor: ToolExecutor):
        self.executor = executor
        self._execution_lock = Lock()

    @staticmethod
    def _details(tool, arguments, previous):
        if isinstance(tool, (CreateFileTool, MoveFileTool)):
            folders = tuple(
                Path(action.action_details["destination"])
                for action in previous if action.tool_name == "create_folder"
            )
            return tool.approval_details(arguments, planned_folders=folders)
        return tool.approval_details(arguments)

    def prepare(
        self, session_id: str, tool_name: str, arguments: dict, *, previous=(), requested_source=None,
    ) -> ToolApproval | None:
        tool = self.executor.registry.get(tool_name)
        if tool is None or not tool.requires_confirmation:
            return None

        ToolArgumentValidator.validate(tool.input_schema, arguments)
        if isinstance(tool, MoveFileTool):
            arguments = resolve_move(arguments, requested_source)
        details = self._details(tool, arguments, previous)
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
    def group(approvals: list[ToolApproval]) -> ToolApproval:
        if len(approvals) == 1:
            return approvals[0]
        actions = [item.model_dump(include=set(ToolAction.model_fields)) for item in approvals]
        prompts = [f"{i}. {item.action_details['prompt']}" for i, item in enumerate(approvals, 1)]
        prompt = f"Approve all {len(actions)} actions in order?\n" + "\n".join(prompts)
        return approvals[0].model_copy(update={
            "tool_name": "batch",
            "arguments": {"actions": actions},
            "action_details": {"prompt": prompt},
        })

    @staticmethod
    def _targets(approval):
        targets = set()
        for action in approval.actions():
            details = action.action_details
            path = details.get("destination") or details.get("path") or details.get("executable")
            if path:
                targets.add((action.tool_name, Path(path)))
        return targets

    def records(self, session_id: str) -> list[ToolApproval]:
        with get_db_connection() as connection:
            return [self._from_row(row) for row in connection.execute(
                "SELECT * FROM tool_approvals WHERE session_id = ? ORDER BY created_at DESC, rowid DESC",
                (session_id,),
            )]

    def save(self, connection: sqlite3.Connection, approval: ToolApproval) -> ToolApproval | None:
        # Caller already holds the SQLite write lock. Recheck after model latency.
        self.expire_pending(connection, approval.session_id)
        rows = connection.execute(
            """SELECT * FROM tool_approvals WHERE session_id = ?
               AND (status IN ('pending','executing') OR approval_id = ?)
               ORDER BY status = 'executing' DESC""",
            (approval.session_id, approval.approval_id),
        )
        targets = self._targets(approval)
        for row in rows:
            existing = self._from_row(row)
            if existing.approval_id == approval.approval_id or (
                existing.arguments == approval.arguments and existing.action_details == approval.action_details
            ):
                return existing
            if targets.intersection(self._targets(existing)):
                # A different payload must never silently replace a reviewed proposal.
                return existing if existing.status == "executing" else None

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
        if timings := get_timings():
            timings.link_approval(approval.approval_id)
        return approval

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ToolApproval:
        data = dict(row)
        for field in ("arguments", "action_details", "result"):
            if data[field] is not None:
                data[field] = json.loads(data[field])
        return ToolApproval.model_validate(data)

    @staticmethod
    def _record_outcome(connection, approval: ToolApproval):
        now = datetime.now(timezone.utc).isoformat()
        # A deferred decision belongs to the original request, even after later turns.
        request = connection.execute(
            """SELECT turn_id FROM messages WHERE conversation_id = ? AND role = 'assistant'
               AND json_extract(metadata, '$.approval_request_id') = ? ORDER BY id DESC LIMIT 1""",
            (approval.session_id, approval.approval_id),
        ).fetchone()
        summary = f"{approval.tool_name} {approval.status}. Requested action: {approval.action_details['prompt']}"
        if approval.result:
            summary += "\nRecorded result: " + json.dumps(approval.result, ensure_ascii=False)
        insert_messages(connection, approval.session_id, [{
            "role": "assistant", "content": summary, "approval_id": approval.approval_id,
            "approval_status": approval.status, "decision": approval.decision,
        }], now, turn_id=request["turn_id"] if request else None)
        connection.execute(
            "UPDATE conversations SET updated_at = MAX(updated_at, ?) WHERE id = ?",
            (now, approval.session_id),
        )

    def expire_pending(self, connection, session_id: str):
        rows = connection.execute(
            """UPDATE tool_approvals SET status = 'expired'
               WHERE session_id = ? AND status = 'pending' AND expires_at <= ?
               RETURNING *""",
            (session_id, datetime.now(timezone.utc).isoformat()),
        ).fetchall()
        for row in rows:
            self._record_outcome(connection, self._from_row(row))

    def pending(self, session_id: str) -> list[ToolApproval]:
        with get_db_connection() as connection:
            self.expire_pending(connection, session_id)
            if not connection.execute("SELECT 1 FROM conversations WHERE id = ?", (session_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Conversation not found")
            rows = connection.execute(
                """SELECT * FROM tool_approvals WHERE session_id = ? AND status = 'pending'
                   ORDER BY created_at, rowid""", (session_id,),
            )
            return [self._from_row(row) for row in rows]

    def unconfirmed(self, session_id: str) -> list[ToolApproval]:
        """Return claims with no saved result, including work that may still be running."""
        with get_db_connection() as connection:
            if not connection.execute("SELECT 1 FROM conversations WHERE id = ?", (session_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Conversation not found")
            rows = connection.execute(
                """SELECT * FROM tool_approvals WHERE session_id = ? AND status = 'executing' AND result IS NULL
                   ORDER BY decided_at, rowid""",
                (session_id,),
            )
            return [self._from_row(row) for row in rows]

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

            approval = self._from_row(row)
            if timings := get_timings():
                timings.link_approval(approval.approval_id)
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
                self._record_outcome(connection, approval)
                return approval

        # The claim is committed before the side effect. A crash leaves an
        # executing row with no result, so future decisions cannot replay it.
        # Serialize target checks and writes across competing approvals in this backend.
        with self._execution_lock:
            result = self._execute(approval)
        approval.status = "succeeded" if result["success"] else "failed"
        approval.result = result
        with get_db_connection() as connection:
            updated = connection.execute(
                """
                UPDATE tool_approvals SET status = ?, result = ?
                WHERE approval_id = ? AND status = 'executing'
                """,
                (approval.status, json.dumps(result, ensure_ascii=False), approval_id),
            )
            if updated.rowcount:
                self._record_outcome(connection, approval)
        return approval

    def _execute(self, approval: ToolApproval) -> dict:
        if approval.tool_name != "batch":
            return self._run_action(approval)

        actions = approval.actions()
        # Check every target before the first side effect, then recheck at each step.
        errors = [self._check_action(action, actions[:index]) for index, action in enumerate(actions)]
        stopped = any(errors)
        results = []
        for action, error in zip(actions, errors):
            if error:
                result = {"tool": action.tool_name, "success": False, "error": error}
            elif stopped:
                result = {"tool": action.tool_name, "success": False, "skipped": True}
            else:
                result = self._run_action(action)
                stopped = not result["success"]
            results.append(result)
        return {"success": not stopped, "tool": "batch", "result": results}

    def _check_action(self, action: ToolAction, previous=()) -> str | None:
        tool = self.executor.registry.get(action.tool_name)
        details = dict(action.action_details)
        details.pop("previous_status", None)
        try:
            if (tool is None or not tool.requires_confirmation
                    or self._details(tool, action.arguments, previous) != details):
                return "The action details changed after the request was created."
        except (ValueError, OSError, RuntimeError) as error:
            return str(error)
        return None

    def _run_action(self, action: ToolAction) -> dict:
        if error := self._check_action(action):
            return {"success": False, "tool": action.tool_name, "error": error}
        return self.executor.execute(
            tool_name=action.tool_name, arguments=action.arguments, confirmed=True,
        )
