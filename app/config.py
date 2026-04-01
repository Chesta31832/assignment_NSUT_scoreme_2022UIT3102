from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from app.models import (
    ExternalStepDefinition,
    FieldRef,
    Operator,
    RuleCondition,
    RuleDefinition,
    WorkflowDefinition,
    WorkflowOutcome,
)


class ConfigStore:
    def __init__(self) -> None:
        self._workflows: dict[str, list[WorkflowDefinition]] = {}

    def load_defaults(self) -> None:
        sample = WorkflowDefinition(
            workflow_id="application_approval",
            version=1,
            description="Default application approval flow",
            input_schema={
                "type": "object",
                "required": ["applicant_name", "credit_score", "income", "country"],
                "properties": {
                    "applicant_name": {"type": "string"},
                    "credit_score": {"type": "number"},
                    "income": {"type": "number"},
                    "country": {"type": "string"},
                    "kyc_verified": {"type": "boolean"},
                    "manual_override": {"type": "boolean"},
                },
                "additionalProperties": True,
            },
            rules=[
                RuleDefinition(
                    id="manual_override",
                    description="Manual override routes immediately to review",
                    condition=RuleCondition(field=FieldRef(path="payload.manual_override"), operator=Operator.eq, value=True),
                    on_true=WorkflowOutcome.manual_review,
                    on_false=WorkflowOutcome.continue_,
                ),
                RuleDefinition(
                    id="kyc_check",
                    description="Reject or review if identity is not verified",
                    condition=RuleCondition(field=FieldRef(path="payload.kyc_verified"), operator=Operator.eq, value=True),
                    on_true=WorkflowOutcome.continue_,
                    on_false=WorkflowOutcome.manual_review,
                ),
                RuleDefinition(
                    id="income_threshold",
                    description="Route to retry if income proof is incomplete",
                    condition=RuleCondition(field=FieldRef(path="payload.income"), operator=Operator.gte, value=50000),
                    on_true=WorkflowOutcome.continue_,
                    on_false=WorkflowOutcome.retry,
                ),
                RuleDefinition(
                    id="credit_score_check",
                    description="Approve only if credit score is above the threshold",
                    condition=RuleCondition(field=FieldRef(path="payload.credit_score"), operator=Operator.gte, value=700),
                    on_true=WorkflowOutcome.approved,
                    on_false=WorkflowOutcome.rejected,
                ),
            ],
            external_step=ExternalStepDefinition(
                id="fraud_screen",
                dependency_name="fraud_service",
                retryable=True,
                max_attempts=3,
            ),
        )
        self._workflows[sample.workflow_id] = [sample]

    def list_workflows(self) -> dict[str, list[WorkflowDefinition]]:
        return deepcopy(self._workflows)

    def set_workflow(self, workflow: WorkflowDefinition) -> None:
        versions = self._workflows.setdefault(workflow.workflow_id, [])
        versions = [item for item in versions if item.version != workflow.version]
        versions.append(workflow)
        versions.sort(key=lambda item: item.version)
        self._workflows[workflow.workflow_id] = versions

    def get_workflow(self, workflow_id: str, version: int | None = None) -> WorkflowDefinition:
        versions = self._workflows.get(workflow_id)
        if not versions:
            raise KeyError(workflow_id)
        if version is None:
            return versions[-1]
        for workflow in versions:
            if workflow.version == version:
                return workflow
        raise KeyError(f"{workflow_id}:{version}")

    def next_version(self, workflow_id: str) -> int:
        versions = self._workflows.get(workflow_id, [])
        return (versions[-1].version if versions else 0) + 1

    def serialize(self) -> dict[str, Any]:
        return {
            "workflows": {
                workflow_id: [workflow.model_dump(mode="json") for workflow in versions]
                for workflow_id, versions in self._workflows.items()
            }
        }

    def export_json(self) -> str:
        import json

        return json.dumps(self.serialize(), indent=2, sort_keys=True)

    def root_dir(self) -> Path:
        return Path.cwd()
