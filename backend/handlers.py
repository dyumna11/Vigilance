"""AWS Lambda handlers for Vigilance guard evaluation and supervisor approval.

These handlers work identically against an injected local InMemoryDynamoStore
(in unit tests) or AWS DynamoDB (`VIGILANCE_USE_AWS=true`), without deploying.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from pydantic import ValidationError

from backend.db import AwsDynamoStore, InMemoryDynamoStore
from backend.guard import (
    ActionProposal,
    ApprovalRequest,
    StoreType,
    evaluate_and_execute_guard,
    process_supervisor_approval,
)

_DEFAULT_LOCAL_STORE: Optional[InMemoryDynamoStore] = None


def get_store(store: Optional[StoreType] = None) -> StoreType:
    """Resolve explicit store, AWS DynamoDB store, or module-level in-memory store."""
    if store is not None:
        return store
    if os.getenv("VIGILANCE_USE_AWS", "").lower() in ("1", "true", "yes"):
        return AwsDynamoStore(
            table_prefix=os.getenv("VIGILANCE_TABLE_PREFIX", "vigilance"),
            region_name=os.getenv("AWS_REGION", "us-east-1"),
        )
    global _DEFAULT_LOCAL_STORE
    if _DEFAULT_LOCAL_STORE is None:
        _DEFAULT_LOCAL_STORE = InMemoryDynamoStore()
    return _DEFAULT_LOCAL_STORE


def _parse_event_body(event: Dict[str, Any]) -> Dict[str, Any]:
    if "body" in event:
        body = event["body"]
        if isinstance(body, str):
            return json.loads(body) if body.strip() else {}
        if isinstance(body, dict):
            return body
    return event


def _response(status_code: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload),
    }


def _decision_status_code(status: str) -> int:
    if status == "allowed":
        return 200
    if status == "pending_approval":
        return 202
    if status in ("blocked", "rejected"):
        return 403
    return 400


def guard_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda entry point for validating and reserving a proposed action."""
    try:
        payload = _parse_event_body(event)
        proposal = ActionProposal.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError) as exc:
        return _response(400, {"error": "Invalid action proposal", "details": str(exc)})

    decision = evaluate_and_execute_guard(proposal, get_store(store))
    return _response(_decision_status_code(decision.status), decision.model_dump())


def approval_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda entry point for supervisor approval of pending high-risk dispatches."""
    try:
        payload = _parse_event_body(event)
        approval = ApprovalRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError) as exc:
        return _response(400, {"error": "Invalid approval payload", "details": str(exc)})

    decision = process_supervisor_approval(approval, get_store(store))
    return _response(_decision_status_code(decision.status), decision.model_dump())
