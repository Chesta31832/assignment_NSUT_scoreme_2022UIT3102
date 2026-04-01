from __future__ import annotations

import argparse
import json

from app.main import service
from app.models import WorkflowRequest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Workflow decision platform CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    submit_parser = subparsers.add_parser("submit", help="Submit a workflow request")
    submit_parser.add_argument("workflow_id")
    submit_parser.add_argument("idempotency_key")
    submit_parser.add_argument("payload_json")

    get_parser = subparsers.add_parser("get", help="Get a request by ID")
    get_parser.add_argument("request_id")

    explain_parser = subparsers.add_parser("explain", help="Explain a decision")
    explain_parser.add_argument("request_id")

    list_parser = subparsers.add_parser("list", help="List requests")
    list_parser.add_argument("--json", action="store_true")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "submit":
        payload = json.loads(args.payload_json)
        request = WorkflowRequest(
            workflow_id=args.workflow_id,
            payload=payload,
            idempotency_key=args.idempotency_key,
        )
        response = service.submit(request)
        print(response.model_dump_json(indent=2, exclude_none=True))
        return

    if args.command == "get":
        response = service.get_request(args.request_id)
        print(response.model_dump_json(indent=2, exclude_none=True))
        return

    if args.command == "explain":
        explanation = service.get_decision_explanation(args.request_id)
        print(json.dumps(explanation, indent=2, default=str))
        return

    if args.command == "list":
        requests = [item.model_dump(mode="json") for item in service.list_requests()]
        if args.json:
            print(json.dumps(requests, indent=2, default=str))
        else:
            for item in requests:
                print(f"{item['request_id']} {item['workflow_id']} {item['status']}")
        return


if __name__ == "__main__":
    main()
