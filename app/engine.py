from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models import (
    AuditEvent,
    DependencyFailureError,
    DecisionResult,
    DecisionTraceItem,
    DependencyResult,
    FieldRef,
    InvalidWorkflowError,
    Operator,
    RuleCondition,
    WorkflowDefinition,
    WorkflowOutcome,
    WorkflowRequest,
)


@dataclass(slots=True)
class DependencySimulator:
    failures_before_success: int = 0
    response_payload: dict[str, Any] | None = None

    def call(self, dependency_name: str, request: WorkflowRequest) -> DependencyResult:
        if self.failures_before_success > 0:
            self.failures_before_success -= 1
            return DependencyResult(dependency_name=dependency_name, success=False, error="Simulated dependency failure")
        return DependencyResult(
            dependency_name=dependency_name,
            success=True,
            response=self.response_payload or {"checked": True, "reference": request.request_id},
        )


class WorkflowEngine:
    def __init__(self, dependency: DependencySimulator | None = None) -> None:
        self.dependency = dependency or DependencySimulator()

    def evaluate(self, workflow: WorkflowDefinition, request: WorkflowRequest) -> tuple[DecisionResult, list[AuditEvent]]:
        trace: list[DecisionTraceItem] = []
        referenced_fields: list[str] = []
        terminal_outcome: WorkflowOutcome | None = None
        triggered_rule: str | None = None

        if not workflow.rules:
            raise InvalidWorkflowError(f"Workflow {workflow.workflow_id} has no rules")

        for rule in workflow.rules:
            field_value = self._resolve_field(rule.condition.field, request)
            referenced_fields.append(rule.condition.field.path)
            matched = self._compare(field_value, rule.condition)
            outcome = rule.on_true if matched else (rule.on_false or WorkflowOutcome.rejected)
            trace.append(
                DecisionTraceItem(
                    rule_id=rule.id,
                    description=rule.description,
                    referenced_field=rule.condition.field.path,
                    field_value=field_value,
                    operator=rule.condition.operator,
                    expected_value=rule.condition.value,
                    matched=matched,
                    outcome=outcome,
                )
            )
            if outcome == WorkflowOutcome.continue_:
                continue
            terminal_outcome = outcome
            triggered_rule = rule.id
            break

        if terminal_outcome is None:
            terminal_outcome = WorkflowOutcome.approved
            reason = "All rules continued; default approval"
        else:
            reason = f"Rule {triggered_rule} produced {terminal_outcome.value}"
        return DecisionResult(
            outcome=terminal_outcome,
            reason=reason,
            triggered_rule=triggered_rule,
            trace=trace,
            referenced_fields=referenced_fields,
        ), self._audit_events(request, workflow, trace, terminal_outcome, reason)

    def run_external_step(self, workflow: WorkflowDefinition, request: WorkflowRequest) -> DependencyResult | None:
        if workflow.external_step is None:
            return None
        return self.dependency.call(workflow.external_step.dependency_name, request)

    def _resolve_field(self, field: FieldRef, request: WorkflowRequest) -> Any:
        parts = field.path.split(".")
        current: Any = request.model_dump()
        for part in parts:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return None
        return current

    def _compare(self, actual: Any, condition: RuleCondition) -> bool:
        expected = condition.value
        operator = condition.operator

        if operator == Operator.exists:
            return actual is not None
        if operator == Operator.eq:
            return actual == expected
        if operator == Operator.ne:
            return actual != expected
        if operator == Operator.gt:
            return actual is not None and expected is not None and actual > expected
        if operator == Operator.gte:
            return actual is not None and expected is not None and actual >= expected
        if operator == Operator.lt:
            return actual is not None and expected is not None and actual < expected
        if operator == Operator.lte:
            return actual is not None and expected is not None and actual <= expected
        if operator == Operator.contains:
            return actual is not None and expected is not None and expected in actual
        if operator == Operator.in_:
            return actual in expected if expected is not None else False
        return False

    def _audit_events(
        self,
        request: WorkflowRequest,
        workflow: WorkflowDefinition,
        trace: list[DecisionTraceItem],
        outcome: WorkflowOutcome,
        reason: str,
    ) -> list[AuditEvent]:
        return [
            AuditEvent(
                request_id=request.request_id or "",
                event_type="decision.evaluated",
                details={
                    "workflow_id": workflow.workflow_id,
                    "workflow_version": workflow.version,
                    "outcome": outcome.value,
                    "reason": reason,
                    "trace": [item.model_dump(mode="json") for item in trace],
                },
            )
        ]
