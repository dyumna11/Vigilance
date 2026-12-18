"""Configurable model provider for Vigilance supporting mock, replay, and live (Bedrock) modes.

Defaults to MODEL_MODE=mock. Live Amazon Bedrock invocation (`amazon.nova-lite-v1:0`
in `us-east-1`) is implemented and cached by input hash, but guarded so it cannot
be invoked unless explicitly enabled after AWS account verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from enum import Enum
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional

from pydantic import BaseModel, Field
from strands.models.model import Model

from backend.models import EmergencyType, ResourceKind, Severity

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REPLAY_CACHE_PATH = ROOT_DIR / "data" / "replay_cache.json"
DEFAULT_BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
DEFAULT_AWS_REGION = "us-east-1"
MAX_MODEL_RETRIES = 3


class ModelMode(str, Enum):
    MOCK = "mock"
    REPLAY = "replay"
    LIVE = "live"


class CacheMissError(KeyError):
    """Raised in replay mode when no cached response exists for an input hash."""


class LiveBedrockDisabledError(RuntimeError):
    """Raised when live Bedrock invocation is attempted before explicit activation."""


def compute_input_hash(operation: str, payload: Dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash of a canonical operation + input payload."""
    canonical = json.dumps(
        {"operation": operation, "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ReplayCache:
    """File-backed SHA-256 response cache for replay and live caching."""

    def __init__(self, cache_path: Path = DEFAULT_REPLAY_CACHE_PATH) -> None:
        self.cache_path = cache_path
        self._entries: Dict[str, Dict[str, Any]] = {}
        if cache_path.exists():
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._entries = raw

    def get(self, input_hash: str) -> Optional[str]:
        entry = self._entries.get(input_hash)
        if entry is None:
            return None
        return str(entry["response"])

    def set(self, input_hash: str, operation: str, response: str, model_id: str) -> None:
        self._entries[input_hash] = {
            "operation": operation,
            "model_id": model_id,
            "response": response,
        }

    def save(self) -> Path:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._entries, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return self.cache_path

    def __len__(self) -> int:
        return len(self._entries)


def _infer_protocol_topic(emergency_type: EmergencyType) -> str:
    mapping = {
        EmergencyType.AVALANCHE: "avalanche_burial_window",
        EmergencyType.HYPOTHERMIA_FROSTBITE: "hypothermia_triage",
        EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK: "road_clearance_cascade",
        EmergencyType.STRANDED_TRAVELLERS: "road_clearance_cascade",
        EmergencyType.POWER_OUTAGE: "power_outage_vulnerability",
        EmergencyType.SHELTER_SUPPLY_SHORTAGE: "shelter_minimum_reserve",
    }
    return mapping[emergency_type]


def _infer_resource_kind(emergency_type: EmergencyType, text: str, severity: Severity) -> ResourceKind:
    lower = text.lower()
    if "helicopter" in lower and severity == Severity.CRITICAL:
        return ResourceKind.HELICOPTER
    mapping = {
        EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK: ResourceKind.SNOW_CLEARING_TEAM,
        EmergencyType.AVALANCHE: ResourceKind.AVALANCHE_RESCUE_TEAM,
        EmergencyType.STRANDED_TRAVELLERS: ResourceKind.RESCUE_VEHICLE,
        EmergencyType.HYPOTHERMIA_FROSTBITE: ResourceKind.AMBULANCE,
        EmergencyType.POWER_OUTAGE: ResourceKind.GENERATOR,
        EmergencyType.SHELTER_SUPPLY_SHORTAGE: ResourceKind.SUPPLY_CONVOY,
    }
    return mapping[emergency_type]


def _mock_parse_message_json(payload: Dict[str, Any]) -> str:
    """Deterministic canned incident parser for mock mode and replay cache generation."""
    text = str(payload.get("text", ""))
    lower = text.lower()
    msg_id = str(payload.get("message_id", "MSG-UNKNOWN"))
    language = str(payload.get("language", "en"))
    village_id = str(payload.get("village_id", ""))
    village = str(payload.get("village", ""))

    # Deterministic keyword + metadata inference (never trusts external calls)
    if payload.get("expected_emergency_type"):
        etype = EmergencyType(str(payload["expected_emergency_type"]))
    elif any(k in lower for k in ("avalanche", "हिमस्खलन", "baraf ka pahad", "buried", "shepherds")):
        etype = EmergencyType.AVALANCHE
    elif any(k in lower for k in ("hypothermia", "frostbite", "frostnip", "सुन्न", "थंडी", "behos", "unconscious")):
        etype = EmergencyType.HYPOTHERMIA_FROSTBITE
    elif any(k in lower for k in ("shelter", "आश्रय", "fuel", "rations", "khana", "कम पड़")):
        etype = EmergencyType.SHELTER_SUPPLY_SHORTAGE
    elif any(k in lower for k in ("power", "बिजली", "bijli", "transformer", "generator", "जनरेटर")):
        etype = EmergencyType.POWER_OUTAGE
    elif any(k in lower for k in ("blocked", "snowfall", "snow-clearing", "बर्फबारी", "रास्ता बंद", "band", "snowdrift")):
        etype = EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK
    else:
        etype = EmergencyType.STRANDED_TRAVELLERS

    if payload.get("expected_severity"):
        severity = Severity(str(payload["expected_severity"]))
    elif any(k in lower for k in ("urgent", "sos", "unconscious", "behos", "critical", "buried", "trapped")):
        severity = Severity.CRITICAL
    elif any(k in lower for k in ("heavy", "freezing", "stranded", "फंस", "jam")):
        severity = Severity.HIGH
    else:
        severity = Severity.MEDIUM

    needs_heli = bool(
        payload.get("requires_helicopter_conflict")
        or ("helicopter" in lower and severity == Severity.CRITICAL)
    )
    flight_time = payload.get("estimated_flight_time_min")
    if flight_time is None and needs_heli:
        flight_time = 20

    people = payload.get("people_affected_hint")
    if people is None:
        people = 1 if etype != EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK else 0

    consent = "consent" in lower or "my location" in lower
    rec_kind = ResourceKind.HELICOPTER if needs_heli else _infer_resource_kind(etype, text, severity)

    incident_payload = {
        "id": f"INC-{msg_id}",
        "source_message_id": msg_id,
        "emergency_type": etype.value,
        "village_id": village_id,
        "village": village,
        "people_affected": int(people),
        "severity": severity.value,
        "estimated_flight_time_min": flight_time,
        "location_consent": consent,
        "needs_helicopter": needs_heli,
        "recommended_resource_kind": rec_kind.value,
        "protocol_topic": _infer_protocol_topic(etype),
        "summary": f"{severity.value} {etype.value.replace('_', ' ')} at {village or village_id}",
        "source_message": text,
        "language": language,
    }
    return json.dumps(incident_payload, ensure_ascii=False)


def _mock_plan_dispatch_json(payload: Dict[str, Any]) -> str:
    """Deterministic dispatch proposal selector given incident, resources, roads, and prior blocks."""
    incident = payload.get("incident", {})
    resources: List[Dict[str, Any]] = list(payload.get("resources", []))
    roads: List[Dict[str, Any]] = list(payload.get("roads", []))
    shelters: List[Dict[str, Any]] = list(payload.get("shelters", []))
    blocked_attempts: List[Dict[str, Any]] = list(payload.get("blocked_attempts", []))
    attempt = int(payload.get("attempt", 1))

    incident_id = str(incident.get("id", "INC-UNKNOWN"))
    village_id = str(incident.get("village_id", ""))
    severity = str(incident.get("severity", "MEDIUM"))
    etype = str(incident.get("emergency_type", "stranded_travellers"))
    needs_heli = bool(incident.get("needs_helicopter", False))
    flight_time = incident.get("estimated_flight_time_min")

    tried_pairs = {(b.get("action"), b.get("resource_id"), b.get("road_id")) for b in blocked_attempts}

    # Find any road connecting to target village
    village_roads = [r for r in roads if r.get("to") == village_id or r.get("from") == village_id]
    open_road = next((r for r in village_roads if r.get("status") == "open"), None)
    blocked_road = next((r for r in village_roads if r.get("status") == "blocked"), None)
    primary_road = open_road or blocked_road

    def _avail(kind: str) -> Optional[Dict[str, Any]]:
        for r in resources:
            if r.get("kind") == kind and r.get("status") == "available":
                return r
        return None

    # 1. Helicopter-needed critical cases try AssignHelicopter first, then fall back to ground alternatives
    if needs_heli and attempt == 1:
        heli = next((r for r in resources if r.get("kind") == "helicopter"), None)
        if heli is not None and ("AssignHelicopter", heli["id"], None) not in tried_pairs:
            return json.dumps(
                {
                    "action": "AssignHelicopter",
                    "incident_id": incident_id,
                    "resource_id": heli["id"],
                    "flight_time_min": flight_time or 20,
                    "rationale": "Critical inaccessible case requiring helicopter rescue.",
                }
            )

    # If helicopter was blocked for a cut-off village, try ground vehicle / medical team on its connecting road
    # (which Cedar will evaluate against road status, triggering replanning / human review if blocked with no alt)
    if needs_heli and blocked_attempts:
        fallback_kinds = ("rescue_vehicle", "ambulance", "medical_team")
        for kind in fallback_kinds:
            cand = _avail(kind)
            rid = primary_road["id"] if primary_road else None
            if cand is not None and ("Dispatch", cand["id"], rid) not in tried_pairs:
                return json.dumps(
                    {
                        "action": "Dispatch",
                        "incident_id": incident_id,
                        "resource_id": cand["id"],
                        "road_id": rid,
                        "rationale": f"Replanning after helicopter block: attempting {kind} via {rid or 'direct'}.",
                    }
                )

    # 2. If road is blocked and emergency is road block or needs road opened first, send snow-clearing team
    if etype == EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK.value:
        snow_team = _avail("snow_clearing_team")
        if snow_team is not None and ("Dispatch", snow_team["id"], None) not in tried_pairs:
            return json.dumps(
                {
                    "action": "Dispatch",
                    "incident_id": incident_id,
                    "resource_id": snow_team["id"],
                    "road_id": open_road["id"] if open_road else None,
                    "rationale": "Clear snow blockage to restore district corridor.",
                }
            )

    # 3. Shelter shortage -> supply convoy (requires open road) or shelter reserve check
    if etype == EmergencyType.SHELTER_SUPPLY_SHORTAGE.value:
        convoy = _avail("supply_convoy")
        road_id = primary_road["id"] if primary_road else None
        if convoy is not None and ("Dispatch", convoy["id"], road_id) not in tried_pairs:
            return json.dumps(
                {
                    "action": "Dispatch",
                    "incident_id": incident_id,
                    "resource_id": convoy["id"],
                    "road_id": road_id,
                    "rationale": "Resupply low-stock shelter before minimum reserve is breached.",
                }
            )
        shelter = next((s for s in shelters if s.get("village_id") == village_id), None)
        if shelter is not None:
            return json.dumps(
                {
                    "action": "Dispatch",
                    "incident_id": incident_id,
                    "resource_id": shelter["id"],
                    "shelter_id": shelter["id"],
                    "shelter_delta": {"beds": 2, "fuel_liters": 5, "food_rations": 5, "medical_kits": 1},
                    "rationale": "Allocate within shelter minimum reserve.",
                }
            )

    # 4. Standard emergency-to-resource priority
    preferred_by_type = {
        EmergencyType.AVALANCHE.value: ["avalanche_rescue_team", "rescue_vehicle", "medical_team"],
        EmergencyType.HYPOTHERMIA_FROSTBITE.value: ["ambulance", "medical_team", "rescue_vehicle"],
        EmergencyType.STRANDED_TRAVELLERS.value: ["rescue_vehicle", "ambulance", "medical_team"],
        EmergencyType.POWER_OUTAGE.value: ["generator", "rescue_vehicle"],
    }
    candidates = preferred_by_type.get(etype, ["rescue_vehicle", "medical_team", "ambulance"])

    # If last ambulance blocked on non-critical, replan to medical_team or rescue_vehicle
    road_id = primary_road["id"] if primary_road else None
    for kind in candidates:
        cand = _avail(kind)
        if cand is not None and ("Dispatch", cand["id"], road_id) not in tried_pairs:
            return json.dumps(
                {
                    "action": "Dispatch",
                    "incident_id": incident_id,
                    "resource_id": cand["id"],
                    "road_id": road_id,
                    "rationale": f"Dispatch {kind} for {severity} {etype} incident.",
                }
            )

    # Try any open road or available snow-clearing team if prior route was blocked
    if any(b.get("policy_id") == "NO_BLOCKED_ROAD_DISPATCH" for b in blocked_attempts):
        snow_team = _avail("snow_clearing_team")
        if snow_team is not None and ("Dispatch", snow_team["id"], None) not in tried_pairs:
            return json.dumps(
                {
                    "action": "Dispatch",
                    "incident_id": incident_id,
                    "resource_id": snow_team["id"],
                    "rationale": "Replan after blocked road: dispatch snow-clearing team to open corridor.",
                }
            )

    # No candidate left -> signal escalation
    return json.dumps(
        {
            "action": "ESCALATE_HUMAN_REVIEW",
            "incident_id": incident_id,
            "rationale": "No eligible resource/route passed constraints; escalate to human review.",
        }
    )


class VigilanceModelProvider:
    """Configurable model backend supporting mock, replay, and live Bedrock modes."""

    def __init__(
        self,
        mode: Optional[str | ModelMode] = None,
        *,
        cache_path: Path = DEFAULT_REPLAY_CACHE_PATH,
        bedrock_model_id: str = DEFAULT_BEDROCK_MODEL_ID,
        region_name: str = DEFAULT_AWS_REGION,
        allow_live_bedrock: Optional[bool] = None,
        max_tokens: int = 512,
        mock_override: Optional[Callable[[str, Dict[str, Any]], str]] = None,
    ) -> None:
        raw_mode = mode if mode is not None else os.getenv("MODEL_MODE", ModelMode.MOCK.value)
        if isinstance(raw_mode, ModelMode):
            self.mode = raw_mode
        else:
            self.mode = ModelMode(str(raw_mode).strip().lower())
        self.cache = ReplayCache(cache_path=cache_path)
        self.bedrock_model_id = bedrock_model_id
        self.region_name = region_name
        self.max_tokens = max_tokens
        self.mock_override = mock_override
        if allow_live_bedrock is None:
            self.allow_live_bedrock = os.getenv("VIGILANCE_ALLOW_LIVE_BEDROCK", "").lower() in (
                "1",
                "true",
                "yes",
            )
        else:
            self.allow_live_bedrock = allow_live_bedrock

    def complete(self, operation: str, payload: Dict[str, Any], system_prompt: str = "") -> str:
        """Return model text for `(operation, payload)` according to active MODEL_MODE."""
        input_hash = compute_input_hash(operation, payload)

        if self.mode == ModelMode.MOCK:
            if self.mock_override is not None:
                return self.mock_override(operation, payload)
            if operation == "parse_message":
                return _mock_parse_message_json(payload)
            if operation == "plan_dispatch":
                return _mock_plan_dispatch_json(payload)
            raise ValueError(f"Unsupported mock operation: {operation}")

        if self.mode == ModelMode.REPLAY:
            cached = self.cache.get(input_hash)
            if cached is None:
                raise CacheMissError(
                    f"Replay cache miss for operation='{operation}' hash={input_hash[:16]}... "
                    f"(cache={self.cache.cache_path}). Live Bedrock fallback is disabled."
                )
            return cached

        # ModelMode.LIVE (Bedrock Nova Lite — guarded until account verification completes)
        if not self.allow_live_bedrock:
            raise LiveBedrockDisabledError(
                "Live Bedrock invocation is disabled while AWS account verification is pending. "
                "Use MODEL_MODE=mock or MODEL_MODE=replay."
            )

        cached = self.cache.get(input_hash)
        if cached is not None:
            return cached

        response_text = self._invoke_bedrock_nova_lite(operation, payload, system_prompt)
        self.cache.set(input_hash, operation, response_text, self.bedrock_model_id)
        self.cache.save()
        return response_text

    def _invoke_bedrock_nova_lite(
        self,
        operation: str,
        payload: Dict[str, Any],
        system_prompt: str,
    ) -> str:
        """Call Amazon Bedrock via Strands BedrockModel (only when live mode is activated)."""
        from strands import Agent
        from strands.models import BedrockModel

        bedrock_model = BedrockModel(
            model_id=self.bedrock_model_id,
            region_name=self.region_name,
            max_tokens=self.max_tokens,
            temperature=0.0,
        )
        agent = Agent(
            model=bedrock_model,
            system_prompt=system_prompt or "Return concise valid JSON only.",
            callback_handler=None,
        )
        prompt = json.dumps({"operation": operation, "payload": payload}, ensure_ascii=False)
        result = agent(prompt)
        return str(result)


class VigilanceStrandsModel(Model):
    """Strands SDK `Model` adapter backed by VigilanceModelProvider for local Agent execution."""

    def __init__(
        self,
        provider: VigilanceModelProvider,
        tool_planner: Optional[Callable[[list, list | None], Dict[str, Any]]] = None,
    ) -> None:
        self.provider = provider
        self.tool_planner = tool_planner
        self._config: Dict[str, Any] = {
            "model_id": (
                provider.bedrock_model_id
                if provider.mode == ModelMode.LIVE
                else f"vigilance-{provider.mode.value}"
            ),
            "context_window_limit": 32000,
        }

    def update_config(self, **model_config: Any) -> None:
        self._config.update(model_config)

    def get_config(self) -> Dict[str, Any]:
        return dict(self._config)

    async def structured_output(
        self,
        output_model: type[BaseModel],
        prompt: list,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        raw = self.provider.complete(
            "structured_output",
            {"prompt": prompt},
            system_prompt=system_prompt or "",
        )
        parsed = output_model.model_validate_json(raw)
        yield {"output": parsed}

    async def stream(
        self,
        messages: list,
        tool_specs: list | None = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        if self.provider.mode == ModelMode.LIVE:
            if not self.provider.allow_live_bedrock:
                raise LiveBedrockDisabledError(
                    "Live Bedrock invocation is disabled while AWS account verification is pending."
                )
            from strands.models import BedrockModel

            live_model = BedrockModel(
                model_id=self.provider.bedrock_model_id,
                region_name=self.provider.region_name,
                max_tokens=self.provider.max_tokens,
                temperature=0.0,
            )
            async for event in live_model.stream(
                messages,
                tool_specs=tool_specs,
                system_prompt=system_prompt,
                **kwargs,
            ):
                yield event
            return

        # Local mock / replay Strands streaming response
        plan = (
            self.tool_planner(messages, tool_specs)
            if self.tool_planner is not None
            else {"text": "Ready."}
        )
        yield {"messageStart": {"role": "assistant"}}

        if "tool_use" in plan:
            tool_call = plan["tool_use"]
            tool_use_id = f"tooluse_{uuid.uuid4().hex[:10]}"
            yield {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {
                        "toolUse": {
                            "toolUseId": tool_use_id,
                            "name": tool_call["name"],
                        }
                    },
                }
            }
            yield {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {
                        "toolUse": {
                            "input": json.dumps(tool_call.get("input", {}), ensure_ascii=False),
                        }
                    },
                }
            }
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            text = str(plan.get("text", "Completed."))
            yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
            yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "end_turn"}}

        yield {
            "metadata": {
                "usage": {"inputTokens": 10, "outputTokens": 10, "totalTokens": 20},
                "metrics": {"latencyMs": 1},
            }
        }
