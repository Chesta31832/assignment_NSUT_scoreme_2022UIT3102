from __future__ import annotations

from fastapi import FastAPI, HTTPException, Path
from fastapi.middleware.cors import CORSMiddleware

from app.config import ConfigStore
from app.engine import DependencySimulator, WorkflowEngine
from app.models import WorkflowConfigUpdate, WorkflowDefinition, WorkflowRequest
from app.service import WorkflowService
from app.storage import SQLiteStorage


def build_service(db_path: str = "workflow.db") -> WorkflowService:
    config_store = ConfigStore()
    config_store.load_defaults()
    storage = SQLiteStorage(db_path)
    engine = WorkflowEngine(DependencySimulator())
    return WorkflowService(config_store=config_store, storage=storage, engine=engine)


service = build_service()


def create_app(db_path: str = "workflow.db") -> FastAPI:
    local_service = build_service(db_path)
    app = FastAPI(title="Workflow Decision Platform", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/workflows/submit")
    def submit_workflow(request: WorkflowRequest):
        return local_service.submit(request)

    @app.get("/workflows/{request_id}")
    def get_workflow(request_id: str = Path(..., min_length=1)):
        try:
            return local_service.get_request(request_id)
        except Exception as exc:
            raise _to_http_exception(exc) from exc

    @app.post("/workflows/{request_id}/retry")
    def retry_workflow(request_id: str = Path(..., min_length=1)):
        try:
            return local_service.retry(request_id)
        except Exception as exc:
            raise _to_http_exception(exc) from exc

    @app.get("/workflows/{request_id}/explain")
    def explain_workflow(request_id: str = Path(..., min_length=1)):
        try:
            return local_service.get_decision_explanation(request_id)
        except Exception as exc:
            raise _to_http_exception(exc) from exc

    @app.get("/workflows")
    def list_workflows():
        return local_service.list_workflows()

    @app.get("/requests")
    def list_requests():
        return local_service.list_requests()

    @app.post("/config/workflows")
    def update_workflow_config(update: WorkflowConfigUpdate):
        return local_service.update_workflow(update.workflow)

    @app.get("/config/workflows")
    def get_workflow_config():
        return local_service.list_workflows()

    @app.post("/admin/dependency/failures/{count}")
    def set_dependency_failures(count: int):
        if count < 0:
            raise HTTPException(status_code=400, detail="count must be non-negative")
        local_service.engine.dependency.failures_before_success = count
        return {"failures_before_success": local_service.engine.dependency.failures_before_success}

    @app.get("/requests/{request_id}/audit")
    def get_audit(request_id: str = Path(..., min_length=1)):
        return local_service.storage.get_audit_events(request_id)

    @app.post("/admin/workflows/reset")
    def reset_defaults():
        local_service.config_store = ConfigStore()
        local_service.config_store.load_defaults()
        return {"status": "reset"}

    app.state.service = local_service
    return app


app = create_app()


def _to_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    from app.models import InvalidWorkflowError, WorkflowNotFoundError

    if isinstance(exc, WorkflowNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, InvalidWorkflowError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))
