"""API Gateway-compatible Lambda handlers for Vigilance.

Endpoints:
  - POST /surge      -> surge_handler
  - GET  /incidents  -> incidents_handler
  - GET  /resources  -> resources_handler
  - GET  /audit      -> audit_handler
  - POST /approve    -> approval_handler
  - POST /guard      -> guard_handler

Uses the local InMemoryDynamoStore by default and switches to AwsDynamoStore
only when VIGILANCE_USE_AWS=true.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field, ValidationError

from backend.agent import SEVERITY_RANK, run_surge
from backend.db import AwsDynamoStore, InMemoryDynamoStore
from backend.generate_data import DEFAULT_DATA_DIR
from backend.guard import (
    ActionProposal,
    ApprovalRequest,
    StoreType,
    evaluate_and_execute_guard,
    process_supervisor_approval,
)
from backend.model_provider import (
    CacheMissError,
    LiveBedrockDisabledError,
    ModelMode,
    VigilanceModelProvider,
)
from backend.operations import forecast_supply, get_protocol
from backend.seed import seed_store
from backend.voice_intake import (
    TranslateRequest,
    VoiceIntakeRequest,
    VoiceVerifyRequest,
    process_voice_intake,
    translate_and_extract_transcript,
    verify_voice_incident,
)
from backend.voice_interpreter import get_llm_status

_DEFAULT_LOCAL_STORE: Optional[InMemoryDynamoStore] = None


class SurgeRequest(BaseModel):
    limit: Optional[int] = Field(default=None, ge=1, le=200)
    mode: Optional[ModelMode] = None
    reset: bool = False


def get_store(store: Optional[StoreType] = None) -> StoreType:
    """Resolve explicit store, AWS DynamoDB store, or seeded local in-memory store."""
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
        seed_store(_DEFAULT_LOCAL_STORE)
    return _DEFAULT_LOCAL_STORE


def reset_default_local_store() -> InMemoryDynamoStore:
    """Reset the module-level local store to a freshly seeded simulation state."""
    global _DEFAULT_LOCAL_STORE
    _DEFAULT_LOCAL_STORE = InMemoryDynamoStore()
    seed_store(_DEFAULT_LOCAL_STORE)
    return _DEFAULT_LOCAL_STORE


def _parse_event_body(event: Dict[str, Any]) -> Dict[str, Any]:
    if "body" in event:
        body = event["body"]
        if body is None:
            return {}
        if isinstance(body, str):
            return json.loads(body) if body.strip() else {}
        if isinstance(body, dict):
            return body
    return event


def _query_params(event: Dict[str, Any]) -> Dict[str, str]:
    params = event.get("queryStringParameters") or {}
    return {str(k): str(v) for k, v in params.items() if v is not None}


def _response(status_code: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(payload, ensure_ascii=False),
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
    """Lambda handler for POST /guard."""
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
    """Lambda handler for POST /approve."""
    try:
        payload = _parse_event_body(event)
        approval = ApprovalRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError) as exc:
        return _response(400, {"error": "Invalid approval payload", "details": str(exc)})

    decision = process_supervisor_approval(approval, get_store(store))
    return _response(_decision_status_code(decision.status), decision.model_dump())


def surge_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
    provider: Optional[VigilanceModelProvider] = None,
) -> Dict[str, Any]:
    """Lambda handler for POST /surge — processes seeded distress messages."""
    try:
        payload = _parse_event_body(event)
        req = SurgeRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _response(400, {"error": "Invalid surge request", "details": str(exc)})

    active_store = get_store(store)
    if req.reset and isinstance(active_store, InMemoryDynamoStore):
        seed_store(active_store, reset_local=True)

    try:
        active_provider = provider or VigilanceModelProvider(mode=req.mode)
    except ValueError as exc:
        return _response(400, {"error": "Invalid MODEL_MODE", "details": str(exc)})

    try:
        summary = run_surge(active_store, active_provider, limit=req.limit)
    except CacheMissError as exc:
        return _response(422, {"error": "Replay cache miss", "details": str(exc)})
    except LiveBedrockDisabledError as exc:
        return _response(503, {"error": "Live Bedrock disabled", "details": str(exc)})

    return _response(200, summary)


def incidents_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /incidents."""
    params = _query_params(event)
    status_filter = params.get("status")
    items = get_store(store).scan("Incidents")
    if status_filter:
        items = [i for i in items if i.get("status") == status_filter]
    items.sort(key=lambda i: (SEVERITY_RANK.get(str(i.get("severity")), 9), str(i.get("id"))))
    return _response(
        200,
        {"is_simulation": True, "count": len(items), "items": items},
    )


def resources_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /resources."""
    params = _query_params(event)
    kind_filter = params.get("kind")
    status_filter = params.get("status")
    items = get_store(store).scan("Resources")
    if kind_filter:
        items = [r for r in items if r.get("kind") == kind_filter]
    if status_filter:
        items = [r for r in items if r.get("status") == status_filter]
    items.sort(key=lambda r: str(r.get("id")))
    return _response(
        200,
        {"is_simulation": True, "count": len(items), "items": items},
    )


def audit_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /audit."""
    params = _query_params(event)
    result_filter = params.get("cedar_result")
    items = get_store(store).scan("AuditLog")
    if result_filter:
        items = [a for a in items if a.get("cedar_result") == result_filter]
    items.sort(key=lambda a: (str(a.get("time", "")), str(a.get("id", ""))))
    return _response(
        200,
        {"is_simulation": True, "count": len(items), "items": items},
    )


def translate_handler(
    event: Dict[str, Any],
    context: Any = None,
) -> Dict[str, Any]:
    """Lambda handler for POST /translate."""
    try:
        payload = _parse_event_body(event)
        req = TranslateRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _response(400, {"error": "Invalid translation request", "details": str(exc)})

    return _response(200, translate_and_extract_transcript(req))


def voice_intake_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for POST /voice-intake."""
    try:
        payload = _parse_event_body(event)
        req = VoiceIntakeRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _response(400, {"error": "Invalid voice intake request", "details": str(exc)})

    try:
        result = process_voice_intake(req, get_store(store))
    except LiveBedrockDisabledError as exc:
        return _response(503, {"error": "Live Bedrock disabled", "details": str(exc)})

    return _response(200, result)


def voice_verify_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for POST /voice-intake/verify."""
    try:
        payload = _parse_event_body(event)
        req = VoiceVerifyRequest.model_validate(payload)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _response(400, {"error": "Invalid verification payload", "details": str(exc)})

    try:
        result = verify_voice_incident(req, get_store(store))
    except KeyError as exc:
        return _response(404, {"error": "Incident not found", "details": str(exc)})

    return _response(200, result)


def llm_status_handler(
    event: Dict[str, Any],
    context: Any = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /llm-status."""
    return _response(200, get_llm_status())


def district_graph_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /district-graph."""
    active_store = get_store(store)
    graph_path = DEFAULT_DATA_DIR / "district_graph.json"
    graph_raw = json.loads(graph_path.read_text(encoding="utf-8"))
    roads = sorted(active_store.scan("Roads"), key=lambda r: str(r.get("id", "")))
    return _response(
        200,
        {
            "is_simulation": True,
            "district_name": graph_raw.get("district_name", "Rudragiri Hill District"),
            "seed": graph_raw.get("seed", 42),
            "villages": graph_raw.get("villages", []),
            "roads": roads or graph_raw.get("roads", []),
        },
    )


def shelters_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /shelters."""
    shelters = sorted(get_store(store).scan("Shelters"), key=lambda s: str(s.get("id", "")))
    enriched = [{**s, "forecast": forecast_supply(s)} for s in shelters]
    return _response(
        200,
        {"is_simulation": True, "count": len(enriched), "items": enriched},
    )


def protocol_handler(
    event: Dict[str, Any],
    context: Any = None,
    *,
    store: Optional[StoreType] = None,
) -> Dict[str, Any]:
    """Lambda handler for GET /protocols/{topic}."""
    path_params = event.get("pathParameters") or {}
    topic = str(path_params.get("topic") or "").strip()
    return _response(200, get_protocol(topic, store=get_store(store)))
