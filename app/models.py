from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator


class WorkflowOutcome(str, Enum):
    continue_ = "continue"
    approved = "approved"
    rejected = "rejected"
    retry = "retry"
    manual_review = "manual_review"


class WorkflowStatus(str, Enum):
    received = "received"
    validating = "validating"
    in_progress = "in_progress"
    approved = "approved"
    rejected = "rejected"
    retry_pending = "retry_pending"
    manual_review = "manual_review"
    completed = "completed"
    failed = "failed"


class Operator(str, Enum):
    eq = "eq"
    ne = "ne"
    gt = "gt"
    gte = "gte"
    lt = "lt"
    lte = "lte"
    contains = "contains"
    in_ = "in"
    exists = "exists"


class FieldRef(BaseModel):
    path: str


class RuleCondition(BaseModel):
    field: FieldRef
    operator: Operator
    value: Any | None = None


class RuleDefinition(BaseModel):
    id: str
    description: str
    condition: RuleCondition
    on_true: WorkflowOutcome
    on_false: WorkflowOutcome | None = None


class ExternalStepDefinition(BaseModel):
    id: str
    dependency_name: str
    retryable: bool = True
    max_attempts: int = 3


class WorkflowDefinition(BaseModel):
    workflow_id: str
    version: int
    description: str
    input_schema: dict[str, Any]
    rules: list[RuleDefinition] = Field(default_factory=list)
    external_step: ExternalStepDefinition | None = None
    final_states: list[WorkflowOutcome] = Field(default_factory=lambda: [WorkflowOutcome.approved, WorkflowOutcome.rejected, WorkflowOutcome.manual_review])


class WorkflowRequest(BaseModel):
    workflow_id: str
    payload: dict[str, Any]
    idempotency_key: str
    request_id: str | None = None

    @model_validator(mode="after")
    def populate_request_id(self) -> "WorkflowRequest":
        if not self.request_id:
            self.request_id = str(uuid4())
        return self


class DecisionTraceItem(BaseModel):
    rule_id: str
    description: str
    referenced_field: str
    field_value: Any
    operator: Operator
    expected_value: Any
    matched: bool
    outcome: WorkflowOutcome


class DecisionResult(BaseModel):
    outcome: WorkflowOutcome
    reason: str
    triggered_rule: str | None = None
    trace: list[DecisionTraceItem] = Field(default_factory=list)
    referenced_fields: list[str] = Field(default_factory=list)


class WorkflowStateRecord(BaseModel):
    request_id: str
    workflow_id: str
    workflow_version: int
    idempotency_key: str
    status: WorkflowStatus
    attempts: int = 0
    last_outcome: WorkflowOutcome | None = None
    manual_review_required: bool = False
    error_message: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    request_id: str
    event_type: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    details: dict[str, Any] = Field(default_factory=dict)


class WorkflowResponse(BaseModel):
    request_id: str
    workflow_id: str
    workflow_version: int
    idempotency_key: str
    status: WorkflowStatus
    outcome: WorkflowOutcome | None = None
    decision: DecisionResult | None = None
    attempts: int
    audit_events: list[AuditEvent] = Field(default_factory=list)
    error_message: str | None = None


class ConfigurableWorkflowRequest(BaseModel):
    workflow_id: str
    payload: dict[str, Any]
    idempotency_key: str
    request_id: str | None = None


class WorkflowConfigUpdate(BaseModel):
    workflow: WorkflowDefinition


class DecisionExplanation(BaseModel):
    request_id: str
    workflow_id: str
    workflow_version: int
    outcome: WorkflowOutcome
    reason: str
    trace: list[DecisionTraceItem]
    state: WorkflowStateRecord


class DependencyResult(BaseModel):
    dependency_name: str
    success: bool
    response: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class WorkflowConfigEnvelope(BaseModel):
    active_version: int
    workflows: dict[str, list[WorkflowDefinition]] = Field(default_factory=dict)


class DuplicateRequestError(Exception):
    pass


class WorkflowNotFoundError(Exception):
    pass


class InvalidWorkflowError(Exception):
    pass


class DependencyFailureError(Exception):
    pass
