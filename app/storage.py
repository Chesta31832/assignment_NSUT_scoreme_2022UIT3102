from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import Lock
from typing import Any

from app.models import AuditEvent, WorkflowStateRecord


class SQLiteStorage:
    def __init__(self, db_path: str | Path = "workflow.db") -> None:
        self.db_path = Path(db_path)
        self._lock = Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_requests (
                    request_id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL,
                    workflow_version INTEGER NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_outcome TEXT,
                    manual_review_required INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    decision_json TEXT,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    FOREIGN KEY(request_id) REFERENCES workflow_requests(request_id) ON DELETE CASCADE
                );
                """
            )

    def upsert_state(self, state: WorkflowStateRecord, payload: dict[str, Any], decision_json: dict[str, Any] | None = None) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO workflow_requests (
                    request_id, workflow_id, workflow_version, idempotency_key, status,
                    attempts, last_outcome, manual_review_required, error_message,
                    created_at, updated_at, decision_json, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(request_id) DO UPDATE SET
                    workflow_id=excluded.workflow_id,
                    workflow_version=excluded.workflow_version,
                    idempotency_key=excluded.idempotency_key,
                    status=excluded.status,
                    attempts=excluded.attempts,
                    last_outcome=excluded.last_outcome,
                    manual_review_required=excluded.manual_review_required,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at,
                    decision_json=excluded.decision_json,
                    payload_json=excluded.payload_json
                """,
                (
                    state.request_id,
                    state.workflow_id,
                    state.workflow_version,
                    state.idempotency_key,
                    state.status.value,
                    state.attempts,
                    state.last_outcome.value if state.last_outcome else None,
                    int(state.manual_review_required),
                    state.error_message,
                    state.created_at.isoformat(),
                    state.updated_at.isoformat(),
                    json.dumps(decision_json, default=str) if decision_json is not None else None,
                    json.dumps(payload, default=str),
                ),
            )

    def save_execution(
        self,
        state: WorkflowStateRecord,
        payload: dict[str, Any],
        decision_json: dict[str, Any] | None,
        events: list[AuditEvent],
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO workflow_requests (
                    request_id, workflow_id, workflow_version, idempotency_key, status,
                    attempts, last_outcome, manual_review_required, error_message,
                    created_at, updated_at, decision_json, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(request_id) DO UPDATE SET
                    workflow_id=excluded.workflow_id,
                    workflow_version=excluded.workflow_version,
                    idempotency_key=excluded.idempotency_key,
                    status=excluded.status,
                    attempts=excluded.attempts,
                    last_outcome=excluded.last_outcome,
                    manual_review_required=excluded.manual_review_required,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at,
                    decision_json=excluded.decision_json,
                    payload_json=excluded.payload_json
                """,
                (
                    state.request_id,
                    state.workflow_id,
                    state.workflow_version,
                    state.idempotency_key,
                    state.status.value,
                    state.attempts,
                    state.last_outcome.value if state.last_outcome else None,
                    int(state.manual_review_required),
                    state.error_message,
                    state.created_at.isoformat(),
                    state.updated_at.isoformat(),
                    json.dumps(decision_json, default=str) if decision_json is not None else None,
                    json.dumps(payload, default=str),
                ),
            )
            if events:
                connection.executemany(
                    """
                    INSERT OR REPLACE INTO audit_events (
                        event_id, request_id, event_type, created_at, details_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            event.event_id,
                            event.request_id,
                            event.event_type,
                            event.created_at.isoformat(),
                            json.dumps(event.details, default=str),
                        )
                        for event in events
                    ],
                )

    def get_state_by_request_id(self, request_id: str) -> WorkflowStateRecord | None:
        record = self.get_request_record(request_id)
        return record[0] if record is not None else None

    def get_state_by_idempotency_key(self, idempotency_key: str) -> WorkflowStateRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT request_id FROM workflow_requests WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if row is None:
                return None
        record = self.get_request_record(row["request_id"])
        return record[0] if record is not None else None

    def get_request_record(self, request_id: str) -> tuple[WorkflowStateRecord, dict[str, Any], dict[str, Any] | None] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM workflow_requests WHERE request_id = ?", (request_id,)).fetchone()
            if row is None:
                return None
            state = WorkflowStateRecord.model_validate(
                {
                    "request_id": row["request_id"],
                    "workflow_id": row["workflow_id"],
                    "workflow_version": row["workflow_version"],
                    "idempotency_key": row["idempotency_key"],
                    "status": row["status"],
                    "attempts": row["attempts"],
                    "last_outcome": row["last_outcome"],
                    "manual_review_required": bool(row["manual_review_required"]),
                    "error_message": row["error_message"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            )
            payload = json.loads(row["payload_json"])
            decision = json.loads(row["decision_json"]) if row["decision_json"] else None
            return state, payload, decision

    def save_audit_events(self, events: list[AuditEvent]) -> None:
        if not events:
            return
        with self._lock, self._connect() as connection:
            connection.executemany(
                """
                INSERT OR REPLACE INTO audit_events (
                    event_id, request_id, event_type, created_at, details_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        event.event_id,
                        event.request_id,
                        event.event_type,
                        event.created_at.isoformat(),
                        json.dumps(event.details, default=str),
                    )
                    for event in events
                ],
            )

    def get_audit_events(self, request_id: str) -> list[AuditEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_events WHERE request_id = ? ORDER BY created_at ASC",
                (request_id,),
            ).fetchall()
            return [
                AuditEvent(
                    event_id=row["event_id"],
                    request_id=row["request_id"],
                    event_type=row["event_type"],
                    created_at=row["created_at"],
                    details=json.loads(row["details_json"]),
                )
                for row in rows
            ]

    def list_requests(self) -> list[WorkflowStateRecord]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM workflow_requests ORDER BY created_at DESC").fetchall()
            return [
                WorkflowStateRecord.model_validate(
                    {
                        "request_id": row["request_id"],
                        "workflow_id": row["workflow_id"],
                        "workflow_version": row["workflow_version"],
                        "idempotency_key": row["idempotency_key"],
                        "status": row["status"],
                        "attempts": row["attempts"],
                        "last_outcome": row["last_outcome"],
                        "manual_review_required": bool(row["manual_review_required"]),
                        "error_message": row["error_message"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                    }
                )
                for row in rows
            ]
