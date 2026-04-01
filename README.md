# Workflow Decision Platform

A configurable workflow decision platform built for the hackathon assignment. It validates structured input, evaluates declarative rules, executes a simulated dependency step, keeps state and audit history, and exposes explainable decisions through a REST API and CLI.

## Features

- Configurable workflow definitions with versioning
- Schema validation for request intake
- Rule evaluation with explainable traces
- Idempotent request handling
- Retry and manual review outcomes
- SQLite-backed state and audit persistence
- Simulated external dependency for failure scenarios

## Quick Start

1. Create and activate a Python 3.11+ environment.
2. Install dependencies:

```bash
pip install -e .[dev]
```

3. Start the API:

```bash
uvicorn app.main:app --reload
```

4. Submit a request:

```bash
curl -X POST http://127.0.0.1:8000/workflows/submit \
  -H "Content-Type: application/json" \
  -d '{
    "workflow_id": "application_approval",
    "idempotency_key": "demo-001",
    "payload": {
      "applicant_name": "Ada",
      "credit_score": 740,
      "income": 120000,
      "country": "US",
      "kyc_verified": true,
      "manual_override": false
    }
  }'
```

## CLI

Submit from the command line:

```bash
python -m app.cli submit application_approval demo-001 '{"applicant_name":"Ada","credit_score":740,"income":120000,"country":"US","kyc_verified":true,"manual_override":false}'
```

Inspect a request:

```bash
python -m app.cli get <request_id>
python -m app.cli explain <request_id>
python -m app.cli list --json
```

## API Endpoints

- `POST /workflows/submit` - submit a workflow request
- `GET /workflows/{request_id}` - fetch current state
- `POST /workflows/{request_id}/retry` - retry a request in retry-pending state
- `GET /workflows/{request_id}/explain` - explain the decision trace
- `GET /requests` - list requests
- `GET /requests/{request_id}/audit` - view audit events
- `GET /config/workflows` - list configured workflows
- `POST /config/workflows` - add or replace a workflow version
- `POST /admin/dependency/failures/{count}` - set simulated dependency failures

## Testing

Run the test suite with:

```bash
pytest
```

## Notes

The default workflow is `application_approval`. Its behavior is controlled by configuration, not hard-coded branching. The external dependency is simulated so dependency failure and retry behavior can be demonstrated locally without external services.
