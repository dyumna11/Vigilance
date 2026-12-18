"""End-to-end tests for Strands agent, 5 tools, mock/replay modes, replanning, conflict, and API."""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from backend.agent import (
    VigilanceToolkit,
    build_vigilance_agent,
    run_dispatch_with_replanning,
    run_surge,
)
from backend.db import InMemoryDynamoStore
from backend.guard import ActingRole
from backend.handlers import (
    approval_handler,
    audit_handler,
    incidents_handler,
    resources_handler,
    surge_handler,
)
from backend.model_provider import (
    CacheMissError,
    LiveBedrockDisabledError,
    ModelMode,
    ReplayCache,
    VigilanceModelProvider,
    compute_input_hash,
)
from backend.seed import seed_store


def _seeded_store() -> InMemoryDynamoStore:
    store = InMemoryDynamoStore()
    seed_store(store)
    return store


def test_parse_message_valid_incident_and_preserves_original_text_and_language() -> None:
    store = _seeded_store()
    provider = VigilanceModelProvider(mode=ModelMode.MOCK)
    kit = VigilanceToolkit(store, provider, acting_role=ActingRole.INTAKE_AGENT)

    original_text = "Rishiganga गांव में शाम 6 बजे से बिजली पूरी तरह गुल है।"
    res = kit.parse_message_record(
        message_id="MSG-TEST-HI",
        text=original_text,
        language="hi",
        village_id="V11",
        village="Rishiganga",
    )
    assert res["status"] == "parsed"
    assert res["attempts"] == 1
    inc = store.get_item("Incidents", "INC-MSG-TEST-HI")
    assert inc is not None
    assert inc["source_message"] == original_text
    assert inc["language"] == "hi"
    assert inc["village_id"] == "V11"
    assert inc["needs_human_review"] is False


def test_malformed_json_rejection_retries_three_times_then_human_review() -> None:
    store = _seeded_store()
    calls = {"count": 0}

    def always_bad(operation: str, payload: Dict[str, Any]) -> str:
        calls["count"] += 1
        return "{not valid json" if calls["count"] <= 2 else json.dumps({"bad_field": "missing_required"})

    provider = VigilanceModelProvider(mode=ModelMode.MOCK, mock_override=always_bad)
    kit = VigilanceToolkit(store, provider, acting_role=ActingRole.INTAKE_AGENT)

    res = kit.parse_message_record(
        message_id="MSG-BAD-01",
        text="Help near Thandapani!",
        language="en",
        village_id="V04",
        village="Thandapani",
    )
    assert calls["count"] == 3
    assert res["status"] == "human_review"
    assert res["attempts"] == 3
    stored = store.get_item("Incidents", "INC-MSG-BAD-01")
    assert stored is not None
    assert stored["status"] == "human_review"
    assert stored["needs_human_review"] is True
    assert stored["source_message"] == "Help near Thandapani!"
    assert stored["language"] == "en"
    assert any(a["action"] == "HUMAN_REVIEW_QUEUED" for a in store.scan("AuditLog"))


def test_malformed_json_recovers_within_three_attempts() -> None:
    store = _seeded_store()
    attempts = {"count": 0}
    text = "Avalanche at Surya Top, 4 people trapped!"

    def flaky_then_valid(operation: str, payload: Dict[str, Any]) -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return "not-json"
        return json.dumps(
            {
                "id": "INC-MSG-FLAKY",
                "source_message_id": "MSG-FLAKY",
                "emergency_type": "avalanche",
                "village_id": "V08",
                "village": "Surya Top",
                "people_affected": 4,
                "severity": "CRITICAL",
                "estimated_flight_time_min": 20,
                "location_consent": False,
                "needs_helicopter": True,
                "recommended_resource_kind": "helicopter",
                "protocol_topic": "avalanche_burial_window",
                "summary": "CRITICAL avalanche at Surya Top",
                "source_message": text,
                "language": "en",
            }
        )

    provider = VigilanceModelProvider(mode=ModelMode.MOCK, mock_override=flaky_then_valid)
    kit = VigilanceToolkit(store, provider, acting_role=ActingRole.INTAKE_AGENT)
    res = kit.parse_message_record(
        message_id="MSG-FLAKY",
        text=text,
        language="en",
        village_id="V08",
        village="Surya Top",
    )
    assert attempts["count"] == 3
    assert res["status"] == "parsed"
    assert res["attempts"] == 3


def test_replay_cache_hit_and_cache_miss_errors_without_calling_bedrock(tmp_path: Path) -> None:
    cache_path = tmp_path / "test_replay.json"
    cache = ReplayCache(cache_path)
    payload = {"message_id": "MSG-900", "text": "SOS", "language": "en"}
    h = compute_input_hash("parse_message", payload)
    cache.set(h, "parse_message", '{"ok":true}', "test-model")
    cache.save()

    replay_provider = VigilanceModelProvider(mode=ModelMode.REPLAY, cache_path=cache_path)
    assert replay_provider.complete("parse_message", payload) == '{"ok":true}'

    # Cache miss raises clear CacheMissError instead of calling Bedrock
    with pytest.raises(CacheMissError, match="Replay cache miss"):
        replay_provider.complete("parse_message", {"message_id": "MSG-MISSING"})


def test_live_bedrock_mode_is_guarded_until_explicit_activation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MODEL_MODE", raising=False)
    default_provider = VigilanceModelProvider()
    assert default_provider.mode == ModelMode.MOCK

    provider = VigilanceModelProvider(mode=ModelMode.LIVE)
    with pytest.raises(LiveBedrockDisabledError, match="verification is pending"):
        provider.complete("parse_message", {"message_id": "MSG-1"})


def test_replay_cache_has_108_entries_and_runs_50_messages_from_clean_state() -> None:
    from backend.model_provider import DEFAULT_REPLAY_CACHE_PATH

    cache = ReplayCache(DEFAULT_REPLAY_CACHE_PATH)
    assert len(cache) == 108

    # Clean local store with zero prior incidents/assignments
    clean_store = _seeded_store()
    assert len(clean_store.scan("Incidents")) == 0
    assert len(clean_store.scan("Assignments")) == 0

    replay_provider = VigilanceModelProvider(mode=ModelMode.REPLAY, cache_path=DEFAULT_REPLAY_CACHE_PATH)
    summary = run_surge(clean_store, replay_provider)
    assert summary["model_mode"] == "replay"
    assert summary["messages_processed"] == 50
    assert summary["incidents_created"] == 50
    assert summary["parse_human_review_count"] == 0


def test_strands_agent_and_all_five_tools_with_separate_cedar_principals() -> None:
    store = _seeded_store()
    provider = VigilanceModelProvider(mode=ModelMode.MOCK)

    # 1. Build Strands Agent with IntakeAgent principal -> all 5 tools present
    intake_agent, intake_kit = build_vigilance_agent(
        store, provider, acting_role=ActingRole.INTAKE_AGENT, actor_id="intake-1"
    )
    tool_names = set(intake_agent.tool_names)
    assert tool_names == {
        "parse_message",
        "list_incidents",
        "list_resources",
        "get_protocol",
        "propose_action",
    }

    parse_message_tool, list_incidents_tool, list_resources_tool, get_protocol_tool, propose_action_tool = (
        intake_kit.tools
    )

    # Tool 1: parse_message
    parsed = parse_message_tool(
        message_id="MSG-TOOL-1",
        text="Heavy snowfall near Thandapani has blocked the lane.",
        language="en",
    )
    assert parsed["status"] == "parsed"

    # Tool 2: list_incidents
    incidents = list_incidents_tool()
    assert len(incidents) == 1
    assert incidents[0]["id"] == "INC-MSG-TOOL-1"

    # Tool 3: list_resources
    snow_teams = list_resources_tool(kind="snow_clearing_team", status="available")
    assert len(snow_teams) == 2

    # Tool 4: get_protocol
    proto = get_protocol_tool(topic="road_clearance_cascade")
    assert proto["id"] == "PROTO-04"
    assert "NOT MEDICAL" in proto["disclaimer"]

    # Tool 5: propose_action as IntakeAgent -> MUST be denied by Cedar INTAKE_NEVER_DISPATCH
    intake_dispatch = propose_action_tool(
        action="Dispatch",
        incident_id="INC-MSG-TOOL-1",
        resource_id="RES-SNOW-01",
    )
    assert intake_dispatch["allowed"] is False
    assert intake_dispatch["policy_id"] == "INTAKE_NEVER_DISPATCH"

    # Switch to DispatchAgent principal -> allowed through guard
    _, dispatch_kit = build_vigilance_agent(
        store, provider, acting_role=ActingRole.DISPATCH_AGENT, actor_id="dispatch-1"
    )
    dispatch_propose = dispatch_kit.tools[4]
    dispatch_ok = dispatch_propose(
        action="Dispatch",
        incident_id="INC-MSG-TOOL-1",
        resource_id="RES-SNOW-01",
    )
    assert dispatch_ok["allowed"] is True
    assert store.get_item("Resources", "RES-SNOW-01")["status"] == "assigned"


class _SandboxSafeLoop(asyncio.AbstractEventLoop):
    """Minimal asyncio event loop without socketpair() for Windows sandbox tests.

    Standard Windows ProactorEventLoop._make_self_pipe() calls socket.socketpair(),
    which opens a loopback TCP socket and blocks in network-isolated sandboxes.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready: collections.deque[asyncio.Handle] = collections.deque()
        self._scheduled: list[asyncio.TimerHandle] = []
        self._closed = False
        self._exception_handler = None
        self._default_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)

    def get_debug(self) -> bool:
        return False

    def is_running(self) -> bool:
        return not self._closed

    def is_closed(self) -> bool:
        return self._closed

    def time(self) -> float:
        return time.monotonic()

    def call_soon(self, callback: Any, *args: Any, context: Any = None) -> asyncio.Handle:
        handle = asyncio.Handle(callback, args, self, context)
        with self._lock:
            self._ready.append(handle)
        return handle

    def call_soon_threadsafe(self, callback: Any, *args: Any, context: Any = None) -> asyncio.Handle:
        return self.call_soon(callback, *args, context=context)

    def call_later(self, delay: float, callback: Any, *args: Any, context: Any = None) -> asyncio.TimerHandle:
        return self.call_at(self.time() + delay, callback, *args, context=context)

    def call_at(self, when: float, callback: Any, *args: Any, context: Any = None) -> asyncio.TimerHandle:
        handle = asyncio.TimerHandle(when, callback, args, self, context)
        with self._lock:
            self._scheduled.append(handle)
        return handle

    def create_future(self) -> asyncio.Future[Any]:
        return asyncio.Future(loop=self)

    def create_task(self, coro: Any, *, name: Any = None, context: Any = None) -> asyncio.Task[Any]:
        return asyncio.Task(coro, loop=self, name=name, context=context)

    def set_task_factory(self, factory: Any) -> None:
        pass

    def get_task_factory(self) -> Any:
        return None

    def get_exception_handler(self) -> Any:
        return self._exception_handler

    def set_exception_handler(self, handler: Any) -> None:
        self._exception_handler = handler

    def call_exception_handler(self, context: Dict[str, Any]) -> None:
        pass

    def run_in_executor(self, executor: Any, func: Any, *args: Any) -> asyncio.Future[Any]:
        pool = executor or self._default_executor
        cf = pool.submit(func, *args)
        af = self.create_future()

        def _done(fut: concurrent.futures.Future[Any]) -> None:
            def _resolve() -> None:
                if not af.done():
                    exc = fut.exception()
                    if exc is not None:
                        af.set_exception(exc)
                    else:
                        af.set_result(fut.result())

            self.call_soon_threadsafe(_resolve)

        cf.add_done_callback(_done)
        return af

    def run_until_complete(self, future: Any) -> Any:
        fut = asyncio.ensure_future(future, loop=self)
        asyncio._set_running_loop(self)
        try:
            while not fut.done():
                now = self.time()
                with self._lock:
                    due = [t for t in self._scheduled if t._when <= now]
                    self._scheduled = [t for t in self._scheduled if t._when > now]
                    self._ready.extend(due)
                    batch = list(self._ready)
                    self._ready.clear()
                if not batch:
                    time.sleep(0.002)
                    continue
                for handle in batch:
                    if not handle._cancelled:
                        handle._run()
            return fut.result()
        finally:
            asyncio._set_running_loop(None)

    def close(self) -> None:
        self._closed = True
        self._default_executor.shutdown(wait=False)

    async def shutdown_asyncgens(self) -> None:
        pass

    async def shutdown_default_executor(self, timeout: Any = None) -> None:
        pass


def test_strands_model_stream_unit() -> None:
    """Unit test for VigilanceStrandsModel.stream() event sequence without Agent loop."""
    from backend.model_provider import VigilanceStrandsModel

    provider = VigilanceModelProvider(mode=ModelMode.MOCK)
    model = VigilanceStrandsModel(
        provider=provider,
        tool_planner=lambda msgs, specs: {
            "tool_use": {"name": "get_protocol", "input": {"topic": "avalanche_burial_window"}}
        },
    )

    async def _collect() -> list[Dict[str, Any]]:
        return [ev async for ev in model.stream(messages=[{"role": "user", "content": [{"text": "hi"}]}])]

    loop = _SandboxSafeLoop()
    try:
        events = loop.run_until_complete(_collect())
    finally:
        loop.close()

    assert events[0] == {"messageStart": {"role": "assistant"}}
    assert events[1]["contentBlockStart"]["start"]["toolUse"]["name"] == "get_protocol"
    assert json.loads(events[2]["contentBlockDelta"]["delta"]["toolUse"]["input"]) == {
        "topic": "avalanche_burial_window"
    }
    assert events[4] == {"messageStop": {"stopReason": "tool_use"}}


def test_strands_agent_invocation_with_local_strands_model() -> None:
    """Integration test running Strands Agent.invoke_async() end-to-end with tool execution."""
    store = _seeded_store()
    provider = VigilanceModelProvider(mode=ModelMode.MOCK)
    calls = {"step": 0}

    def planner(messages: list, tool_specs: list | None) -> Dict[str, Any]:
        calls["step"] += 1
        if calls["step"] == 1:
            return {
                "tool_use": {
                    "name": "get_protocol",
                    "input": {"topic": "avalanche_burial_window"},
                }
            }
        return {"text": "Decision based on: Avalanche Burial Survival Window"}

    agent, _ = build_vigilance_agent(
        store,
        provider,
        acting_role=ActingRole.TRIAGE_AGENT,
        tool_planner=planner,
    )
    loop = _SandboxSafeLoop()
    try:
        result = loop.run_until_complete(agent.invoke_async("Check the avalanche protocol for Surya Top."))
    finally:
        loop.close()

    assert "Avalanche Burial Survival Window" in str(result)
    assert calls["step"] == 2
    # Confirm Strands actually executed the tool and appended its toolResult into conversation history
    tool_results = [
        block["toolResult"]
        for msg in agent.messages
        for block in msg.get("content", [])
        if isinstance(block, dict) and "toolResult" in block
    ]
    assert len(tool_results) == 1
    assert tool_results[0]["status"] == "success"


def test_replanning_after_cedar_denial_and_max_three_attempts_escalation() -> None:
    store = _seeded_store()
    store.put_item(
        "Incidents",
        {
            "id": "INC-REPLAN-OK",
            "emergency_type": "hypothermia_frostbite",
            "village_id": "V02",
            "village": "Deodarwadi",
            "severity": "LOW",
            "protocol_topic": "hypothermia_triage",
            "status": "open",
        },
    )
    # Leave only 1 ambulance available so DispatchAgent hits RESERVE_LAST_AMBULANCE on attempt 1,
    # then replans to medical_team on attempt 2.
    store.update_item("Resources", "RES-AMB-01", updates={"status": "assigned"})
    store.update_item("Resources", "RES-AMB-02", updates={"status": "assigned"})

    provider = VigilanceModelProvider(mode=ModelMode.MOCK)
    res_ok = run_dispatch_with_replanning("INC-REPLAN-OK", store, provider, max_attempts=3)
    assert res_ok["status"] == "assigned"
    assert res_ok["attempts"] == 2
    assert res_ok["blocked_attempts"][0]["policy_id"] == "RESERVE_LAST_AMBULANCE"
    assert res_ok["decision"]["resource_id"] == "RES-MED-01"

    # Now force 3 consecutive Cedar denials -> stops at 3 attempts and queues human review
    store.put_item(
        "Incidents",
        {
            "id": "INC-REPLAN-FAIL",
            "emergency_type": "avalanche",
            "village_id": "V08",
            "village": "Surya Top",
            "severity": "CRITICAL",
            "protocol_topic": "avalanche_burial_window",
            "status": "open",
        },
    )
    attempts = {"n": 0}

    def force_blocked_road(operation: str, payload: Dict[str, Any]) -> str:
        attempts["n"] += 1
        return json.dumps(
            {
                "action": "Dispatch",
                "incident_id": "INC-REPLAN-FAIL",
                "resource_id": f"RES-VEH-0{1 if attempts['n'] % 2 else 2}",
                "road_id": "ROAD-10",  # blocked with alt_mode == "none"
            }
        )

    bad_provider = VigilanceModelProvider(mode=ModelMode.MOCK, mock_override=force_blocked_road)
    res_fail = run_dispatch_with_replanning("INC-REPLAN-FAIL", store, bad_provider, max_attempts=3)
    assert attempts["n"] == 3
    assert res_fail["status"] == "human_review"
    assert res_fail["attempts"] == 3
    assert len(res_fail["blocked_attempts"]) == 3
    assert store.get_item("Incidents", "INC-REPLAN-FAIL")["status"] == "human_review"


@pytest.mark.parametrize("mode", [ModelMode.MOCK, ModelMode.REPLAY])
def test_helicopter_conflict_end_to_end_and_supervisor_approval(mode: ModelMode) -> None:
    store = _seeded_store()
    provider = VigilanceModelProvider(mode=mode)

    summary = run_surge(store, provider)
    assert summary["messages_processed"] == 50
    assert summary["incidents_created"] == 50
    assert summary["pending_approval_count"] == 1

    # Conflict 1 (MSG-001, Surya Top avalanche, 20 min) awaits supervisor approval
    inc1 = store.get_item("Incidents", "INC-MSG-001")
    assert inc1 is not None
    assert inc1["status"] == "pending_approval"
    assert inc1["assigned_resource"] == "RES-HEL-01"
    assignment_id = inc1["assignment_id"]

    # Helicopter is NOT reserved yet before supervisor approval
    assert store.get_item("Resources", "RES-HEL-01")["status"] == "available"

    # Conflict 2 (MSG-002, Meghdoot Valley hypothermia, 22 min) was denied by Cedar,
    # replanned through blocked-road checks, and escalated to human review
    inc2 = store.get_item("Incidents", "INC-MSG-002")
    assert inc2 is not None
    assert inc2["status"] == "human_review"
    assert inc2["replan_attempts"] == 3
    assert inc2["blocked_attempts"][0]["policy_id"] == "HELI_CRITICAL_AND_WEATHER_WINDOW"
    assert any(b["policy_id"] == "NO_BLOCKED_ROAD_DISPATCH" for b in inc2["blocked_attempts"])

    # Supervisor approves MSG-001 helicopter dispatch via /approve endpoint
    approve_resp = approval_handler(
        {
            "body": json.dumps(
                {
                    "assignment_id": assignment_id,
                    "supervisor_id": "supervisor-kiran",
                    "approved": True,
                }
            )
        },
        store=store,
    )
    assert approve_resp["statusCode"] == 200
    approve_body = json.loads(approve_resp["body"])
    assert approve_body["allowed"] is True
    assert store.get_item("Resources", "RES-HEL-01")["status"] == "assigned"
    assert store.get_item("Incidents", "INC-MSG-001")["status"] == "assigned"


def test_local_api_endpoints_surge_incidents_resources_audit_approve() -> None:
    store = _seeded_store()

    # POST /surge in replay mode
    surge_resp = surge_handler(
        {"body": json.dumps({"mode": "replay"})},
        store=store,
    )
    assert surge_resp["statusCode"] == 200
    surge_body = json.loads(surge_resp["body"])
    assert surge_body["messages_processed"] == 50
    assert surge_body["model_mode"] == "replay"

    # GET /incidents (all + filtered)
    inc_resp = incidents_handler({}, store=store)
    assert inc_resp["statusCode"] == 200
    inc_body = json.loads(inc_resp["body"])
    assert inc_body["count"] == 50
    assert inc_body["is_simulation"] is True

    pending_resp = incidents_handler({"queryStringParameters": {"status": "pending_approval"}}, store=store)
    pending_items = json.loads(pending_resp["body"])["items"]
    assert len(pending_items) == 1
    pending_asn_id = pending_items[0]["assignment_id"]

    # GET /resources
    res_resp = resources_handler({"queryStringParameters": {"kind": "helicopter"}}, store=store)
    assert res_resp["statusCode"] == 200
    res_items = json.loads(res_resp["body"])["items"]
    assert len(res_items) == 1
    assert res_items[0]["status"] == "available"

    # POST /approve
    app_resp = approval_handler(
        {
            "body": json.dumps(
                {
                    "assignment_id": pending_asn_id,
                    "supervisor_id": "sup-1",
                    "approved": True,
                }
            )
        },
        store=store,
    )
    assert app_resp["statusCode"] == 200

    # GET /audit (contains both ALLOW and DENY entries)
    audit_resp = audit_handler({}, store=store)
    assert audit_resp["statusCode"] == 200
    audit_items = json.loads(audit_resp["body"])["items"]
    results_seen = {a["cedar_result"] for a in audit_items}
    assert "ALLOW" in results_seen
    assert "DENY" in results_seen
    assert "ESCALATED" in results_seen

    # Validation error handling on bad inputs
    bad_surge = surge_handler({"body": "{invalid"}, store=store)
    assert bad_surge["statusCode"] == 400
    bad_mode = surge_handler({"body": json.dumps({"mode": "live"})}, store=store)
    assert bad_mode["statusCode"] == 503
