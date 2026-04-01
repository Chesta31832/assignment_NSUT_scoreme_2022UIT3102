from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import WorkflowConfigUpdate, WorkflowDefinition, WorkflowOutcome


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = create_app(str(tmp_path / "workflow.db"))
    return TestClient(app)


@pytest.fixture()
def approved_payload() -> dict[str, object]:
    return {
        "applicant_name": "Ada Lovelace",
        "credit_score": 740,
        "income": 120000,
        "country": "US",
        "kyc_verified": True,
        "manual_override": False,
    }


def submit(client: TestClient, workflow_id: str, key: str, payload: dict[str, object]):
    return client.post(
        "/workflows/submit",
        json={"workflow_id": workflow_id, "idempotency_key": key, "payload": payload},
    )


def test_happy_path_and_audit_trail(client: TestClient, approved_payload: dict[str, object]):
    response = submit(client, "application_approval", "demo-001", approved_payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["outcome"] == "approved"
    assert body["decision"]["triggered_rule"] == "credit_score_check"

    request_id = body["request_id"]
    explain = client.get(f"/workflows/{request_id}/explain")
    assert explain.status_code == 200
    explanation = explain.json()
    assert explanation["outcome"] == "approved"
    assert len(explanation["trace"]) >= 3

    audit = client.get(f"/requests/{request_id}/audit")
    assert audit.status_code == 200
    audit_events = audit.json()
    assert any(event["event_type"] == "decision.evaluated" for event in audit_events)
    assert any(event["event_type"] == "state.updated" for event in audit_events)


def test_invalid_input_returns_422(client: TestClient):
    response = submit(
        client,
        "application_approval",
        "demo-invalid",
        {"applicant_name": "Ada", "credit_score": 740},
    )
    assert response.status_code == 422
    assert "Missing required field" in response.json()["detail"]


def test_duplicate_request_uses_idempotency(client: TestClient, approved_payload: dict[str, object]):
    first = submit(client, "application_approval", "duplicate-key", approved_payload)
    second = submit(client, "application_approval", "duplicate-key", approved_payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["request_id"] == second.json()["request_id"]
    assert first.json()["status"] == second.json()["status"]


def test_dependency_failure_and_retry_flow(client: TestClient, approved_payload: dict[str, object]):
    failure_setup = client.post("/admin/dependency/failures/1")
    assert failure_setup.status_code == 200

    response = submit(client, "application_approval", "retry-key", approved_payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "retry_pending"
    assert body["outcome"] == "retry"

    retry = client.post(f"/workflows/{body['request_id']}/retry")
    assert retry.status_code == 200
    retry_body = retry.json()
    assert retry_body["status"] == "completed"
    assert retry_body["outcome"] == "approved"
    assert retry_body["attempts"] == 1


def test_rule_change_creates_new_version(client: TestClient, approved_payload: dict[str, object]):
    first = submit(client, "application_approval", "version-1", approved_payload)
    assert first.status_code == 200
    assert first.json()["workflow_version"] == 1

    updated_workflow = WorkflowDefinition(
        workflow_id="application_approval",
        version=2,
        description="Tightened approval policy",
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
            {
                "id": "manual_override",
                "description": "Manual override routes immediately to review",
                "condition": {"field": {"path": "payload.manual_override"}, "operator": "eq", "value": True},
                "on_true": "manual_review",
                "on_false": "continue",
            },
            {
                "id": "kyc_check",
                "description": "Reject or review if identity is not verified",
                "condition": {"field": {"path": "payload.kyc_verified"}, "operator": "eq", "value": True},
                "on_true": "continue",
                "on_false": "manual_review",
            },
            {
                "id": "income_threshold",
                "description": "Route to retry if income proof is incomplete",
                "condition": {"field": {"path": "payload.income"}, "operator": "gte", "value": 50000},
                "on_true": "continue",
                "on_false": "retry",
            },
            {
                "id": "credit_score_check",
                "description": "Approve only if credit score is above the threshold",
                "condition": {"field": {"path": "payload.credit_score"}, "operator": "gte", "value": 800},
                "on_true": "approved",
                "on_false": "rejected",
            },
        ],
        external_step={"id": "fraud_screen", "dependency_name": "fraud_service", "retryable": True, "max_attempts": 3},
    )
    update_response = client.post("/config/workflows", json={"workflow": updated_workflow.model_dump(mode="json")})
    assert update_response.status_code == 200

    second = submit(client, "application_approval", "version-2", approved_payload)
    assert second.status_code == 200
    assert second.json()["workflow_version"] == 2
    assert second.json()["outcome"] == "rejected"


def test_partial_save_failure_returns_503(client: TestClient, approved_payload: dict[str, object]):
    service = client.app.state.service

    def broken_save(*args, **kwargs):
        raise RuntimeError("simulated persistence failure")

    service.storage.save_execution = broken_save  # type: ignore[assignment]

    response = submit(client, "application_approval", "save-failure", approved_payload)
    assert response.status_code == 503
    assert "Failed to persist workflow execution" in response.json()["detail"]
