# Architecture

## Overview

The platform is a configuration-driven workflow decision engine exposed through a REST API and CLI. It accepts structured requests, validates the payload against a workflow schema, evaluates rules in order, optionally calls a simulated external dependency, persists state and audit history in SQLite, and returns an explainable decision result.

The current implementation is intentionally compact and demo-friendly. Workflow definitions are held in memory, seeded with a default configuration at startup, and can be updated through the API without changing the engine code.

## Components

- API layer: FastAPI routes for submit, retry, explain, list, and config management.
- Configuration store: in-memory versioned workflow definitions loaded with defaults and mutable through the admin API.
- Engine: deterministic rule evaluator plus external dependency simulator.
- Service layer: orchestration, idempotency handling, state transitions, and response assembly.
- Storage layer: SQLite persistence for workflow state and append-only audit events.
- CLI: lightweight command-line entrypoint for local demos.

## Data Flow

1. A client submits a workflow request with a workflow ID, payload, and idempotency key.
2. The service checks whether the idempotency key already exists and returns the stored response if it does.
3. The payload is validated against the workflow schema.
4. The engine evaluates rules in order and emits a decision trace.
5. If the workflow includes an external step and the request reached approval, the dependency simulator runs and can return a success or failure.
6. The service updates the workflow state, stores the execution atomically, and returns the final response.
7. Retry attempts reuse the stored payload and the stored workflow version so history remains stable.

## Configuration Model

Each workflow definition contains:

- `workflow_id`
- `version`
- `description`
- `input_schema`
- ordered `rules`
- optional `external_step`
- final states

Rules are declarative and compare a referenced field against an operator and value. The engine supports equality, inequality, ordering, containment, membership, and existence checks. The current default workflow also supports a non-terminal continue outcome so rules can be evaluated in sequence until one produces a terminal decision.

## Idempotency and Consistency

The idempotency key is the deduplication key in SQLite. If the same key is submitted again, the service returns the existing record. State, payload, and decision JSON are stored together with the workflow record, and audit events are written transactionally with the state update so the system does not leave partially saved executions behind.

## Failure Handling

- Validation failures return 422 responses before execution.
- Dependency failures move the state to retry pending or manual review depending on retry policy.
- Retry attempts reuse the stored workflow version and original payload.
- Audit events capture the decision trace, dependency outcome, and state update.
- Partial save failures are surfaced as 503 responses so the client knows the execution was not committed.

## API Surface

The implemented endpoints are:

- POST /workflows/submit
- GET /workflows/{request_id}
- POST /workflows/{request_id}/retry
- GET /workflows/{request_id}/explain
- GET /workflows
- GET /requests
- GET /requests/{request_id}/audit
- GET /config/workflows
- POST /config/workflows
- POST /admin/dependency/failures/{count}
- POST /admin/workflows/reset

## Trade-offs

- SQLite keeps the implementation simple and portable for the hackathon, but PostgreSQL would be a better production target for concurrency and scale.
- The typed rule model is easier to test and explain than a free-form eval-based DSL.
- A Python-defined configuration model is easier to ship quickly than a YAML loader, though YAML or JSON could be added later without changing the engine shape.

## Scaling Considerations

- Move the storage layer behind an interface and replace SQLite with PostgreSQL.
- Persist workflow config versions in a database or config service if runtime edits need to survive restarts.
- Offload dependency execution to a queue if long-running or unreliable integrations grow.
- Partition audit storage by request or date if audit volume increases significantly.
- Add optimistic locking or row-versioning if multiple workers need to update the same request record concurrently.
