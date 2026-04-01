from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from app.config import ConfigStore
from app.engine import DependencySimulator, WorkflowEngine
from app.models import (
    AuditEvent,
    DecisionResult,
    DependencyFailureError,
    DuplicateRequestError,
    InvalidWorkflowError,
    WorkflowDefinition,
    WorkflowNotFoundError,
    WorkflowOutcome,
    WorkflowRequest,
    WorkflowResponse,
    WorkflowStateRecord,
    WorkflowStatus,
)
from app.storage import SQLiteStorage


@dataclass(slots=True)
class WorkflowService:
    config_store: ConfigStore
    storage: SQLiteStorage
    engine: WorkflowEngine

    def submit(self, request: WorkflowRequest) -> WorkflowResponse:
        workflow = self._get_workflow(request.workflow_id)
        existing = self.storage.get_state_by_idempotency_key(request.idempotency_key)
        if existing is not None:
            return self._build_response(existing)

        self._validate_payload(workflow, request.payload)
        state = WorkflowStateRecord(
            request_id=request.request_id or "",
            workflow_id=request.workflow_id,
            workflow_version=workflow.version,
            idempotency_key=request.idempotency_key,
            status=WorkflowStatus.validating,
        )
        self.storage.upsert_state(state, request.payload)

        decision, audit_events = self.engine.evaluate(workflow, request)
        state = self._apply_decision(state, decision)

        external_event: AuditEvent | None = None
        if state.status == WorkflowStatus.approved and workflow.external_step is not None:
            dependency_result = self.engine.run_external_step(workflow, request)
            external_event = AuditEvent(
                request_id=state.request_id,
                event_type="dependency.executed",
                details={
                    "dependency_name": dependency_result.dependency_name if dependency_result else workflow.external_step.dependency_name,
                    "success": bool(dependency_result.success) if dependency_result else False,
                    "response": dependency_result.response if dependency_result else {},
                    "error": dependency_result.error if dependency_result else "missing dependency result",
                },
            )
            if dependency_result is not None and not dependency_result.success:
                state.attempts += 1
                state.error_message = dependency_result.error
                if workflow.external_step.retryable and state.attempts < workflow.external_step.max_attempts:
                    state.status = WorkflowStatus.retry_pending
                    state.last_outcome = WorkflowOutcome.retry
                else:
                    state.status = WorkflowStatus.manual_review
                    state.manual_review_required = True
                    state.last_outcome = WorkflowOutcome.manual_review
            elif dependency_result is not None:
                state.status = WorkflowStatus.completed
        else:
            state.status = self._final_status_from_outcome(state.last_outcome)

        state.updated_at = datetime.now(timezone.utc)
        audit_events = [*audit_events]
        if external_event is not None:
            audit_events.append(external_event)
        audit_events.append(
            AuditEvent(
                request_id=state.request_id,
                event_type="state.updated",
                details={
                    "status": state.status.value,
                    "outcome": state.last_outcome.value if state.last_outcome else None,
                    "attempts": state.attempts,
                    "error_message": state.error_message,
                },
            )
        )
        self._save_execution(state, request.payload, decision, audit_events)
        return self._build_response(state, decision, audit_events)

    def retry(self, request_id: str) -> WorkflowResponse:
        record = self.storage.get_request_record(request_id)
        if record is None:
            raise WorkflowNotFoundError(request_id)
        state, payload, _ = record
        if state.status not in {WorkflowStatus.retry_pending, WorkflowStatus.failed}:
            return self._build_response(state)
        workflow = self._get_workflow(state.workflow_id, state.workflow_version)
        request = WorkflowRequest(
            request_id=request_id,
            workflow_id=state.workflow_id,
            payload=payload,
            idempotency_key=state.idempotency_key,
        )
        decision, audit_events = self.engine.evaluate(workflow, request)
        state = self._apply_decision(state, decision)
        dependency_result = self.engine.run_external_step(workflow, request)
        if dependency_result is not None and not dependency_result.success:
            state.attempts += 1
            state.error_message = dependency_result.error
            if workflow.external_step and workflow.external_step.retryable and state.attempts < workflow.external_step.max_attempts:
                state.status = WorkflowStatus.retry_pending
                state.last_outcome = WorkflowOutcome.retry
            else:
                state.status = WorkflowStatus.manual_review
                state.manual_review_required = True
                state.last_outcome = WorkflowOutcome.manual_review
        elif dependency_result is not None:
            state.status = WorkflowStatus.completed
            state.error_message = None
        state.updated_at = datetime.now(timezone.utc)
        audit_events.append(
            AuditEvent(
                request_id=request_id,
                event_type="retry.attempted",
                details={"attempts": state.attempts, "status": state.status.value},
            )
        )
        self._save_execution(state, payload, decision, audit_events)
        return self._build_response(state, decision, audit_events)

    def get_request(self, request_id: str) -> WorkflowResponse:
        state = self.storage.get_state_by_request_id(request_id)
        if state is None:
            raise WorkflowNotFoundError(request_id)
        return self._build_response(state)

    def list_requests(self) -> list[WorkflowResponse]:
        return [self._build_response(state) for state in self.storage.list_requests()]

    def get_decision_explanation(self, request_id: str) -> dict[str, Any]:
        state = self.storage.get_state_by_request_id(request_id)
        if state is None:
            raise WorkflowNotFoundError(request_id)
        audits = self.storage.get_audit_events(request_id)
        decision_audit = next((event for event in audits if event.event_type == "decision.evaluated"), None)
        if decision_audit is None:
            raise InvalidWorkflowError("Decision audit not found")
        return {
            "request_id": request_id,
            "workflow_id": state.workflow_id,
            "workflow_version": state.workflow_version,
            "outcome": state.last_outcome.value if state.last_outcome else None,
            "reason": decision_audit.details.get("reason"),
            "trace": decision_audit.details.get("trace", []),
            "state": state.model_dump(mode="json"),
        }

    def update_workflow(self, workflow: WorkflowDefinition) -> WorkflowDefinition:
        self.config_store.set_workflow(workflow)
        return workflow

    def list_workflows(self) -> dict[str, list[WorkflowDefinition]]:
        return self.config_store.list_workflows()

    def _get_workflow(self, workflow_id: str, version: int | None = None) -> WorkflowDefinition:
        try:
            return self.config_store.get_workflow(workflow_id, version)
        except KeyError as exc:
            raise WorkflowNotFoundError(workflow_id) from exc

    def _validate_payload(self, workflow: WorkflowDefinition, payload: dict[str, Any]) -> None:
        schema = workflow.input_schema
        required = schema.get("required", [])
        properties = schema.get("properties", {})
        for key in required:
            if key not in payload:
                raise HTTPException(status_code=422, detail=f"Missing required field: {key}")
        for key, value in payload.items():
            expected_type = properties.get(key, {}).get("type")
            if expected_type is None:
                continue
            if expected_type == "string" and not isinstance(value, str):
                raise HTTPException(status_code=422, detail=f"Field {key} must be a string")
            if expected_type == "number" and not isinstance(value, (int, float)):
                raise HTTPException(status_code=422, detail=f"Field {key} must be a number")
            if expected_type == "boolean" and not isinstance(value, bool):
                raise HTTPException(status_code=422, detail=f"Field {key} must be a boolean")

    def _apply_decision(self, state: WorkflowStateRecord, decision: DecisionResult) -> WorkflowStateRecord:
        state.last_outcome = decision.outcome
        if decision.outcome == WorkflowOutcome.approved:
            state.status = WorkflowStatus.approved
        elif decision.outcome == WorkflowOutcome.rejected:
            state.status = WorkflowStatus.rejected
        elif decision.outcome == WorkflowOutcome.manual_review:
            state.status = WorkflowStatus.manual_review
            state.manual_review_required = True
        elif decision.outcome == WorkflowOutcome.retry:
            state.status = WorkflowStatus.retry_pending
        return state

    def _final_status_from_outcome(self, outcome: WorkflowOutcome | None) -> WorkflowStatus:
        if outcome == WorkflowOutcome.approved:
            return WorkflowStatus.completed
        if outcome == WorkflowOutcome.rejected:
            return WorkflowStatus.rejected
        if outcome == WorkflowOutcome.manual_review:
            return WorkflowStatus.manual_review
        if outcome == WorkflowOutcome.retry:
            return WorkflowStatus.retry_pending
        return WorkflowStatus.failed

    def _build_response(
        self,
        state: WorkflowStateRecord,
        decision: DecisionResult | None = None,
        audit_events: list[AuditEvent] | None = None,
    ) -> WorkflowResponse:
        if decision is None and state.request_id:
            audits = self.storage.get_audit_events(state.request_id)
            decision_audit = next((event for event in audits if event.event_type == "decision.evaluated"), None)
            if decision_audit is not None:
                decision = DecisionResult.model_validate(
                    {
                        "outcome": decision_audit.details.get("outcome"),
                        "reason": decision_audit.details.get("reason"),
                        "triggered_rule": decision_audit.details.get("trace", [{}])[0].get("rule_id") if decision_audit.details.get("trace") else None,
                        "trace": decision_audit.details.get("trace", []),
                        "referenced_fields": [item.get("referenced_field") for item in decision_audit.details.get("trace", [])],
                    }
                )
        outcome = state.last_outcome if state.last_outcome is not None else (decision.outcome if decision is not None else None)
        return WorkflowResponse(
            request_id=state.request_id,
            workflow_id=state.workflow_id,
            workflow_version=state.workflow_version,
            idempotency_key=state.idempotency_key,
            status=state.status,
            outcome=outcome,
            decision=decision,
            attempts=state.attempts,
            audit_events=audit_events or self.storage.get_audit_events(state.request_id),
            error_message=state.error_message,
        )

    def _save_execution(
        self,
        state: WorkflowStateRecord,
        payload: dict[str, Any],
        decision: DecisionResult,
        audit_events: list[AuditEvent],
    ) -> None:
        try:
            self.storage.save_execution(state, payload, decision.model_dump(mode="json"), audit_events)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Failed to persist workflow execution: {exc}") from exc

