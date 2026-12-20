"""Modular LLM interpreter for Vigilance voice transcripts (Gemini API or local Ollama).

Accepts a caller's verbatim transcript in English, Hindi, or Hinglish and extracts:
- detected language + confidence
- faithful English translation
- structured emergency fields (village, category, severity, people affected, risks,
  road/weather concerns, missing information, recommended resource kind, protocol topic)
- concise dispatcher summary note

Security & safety guarantees:
- API keys (GEMINI_API_KEY / GOOGLE_API_KEY) are read strictly on the backend from environment
  variables and are never returned to or stored in frontend code.
- The LLM only interprets the caller's transcript; it NEVER bypasses Cedar policies, never
  dispatches resources autonomously, and never replaces the verbatim source transcript.
- If the selected provider is unavailable or returns malformed output, the module reports
  honestly that fallback occurred instead of pretending the LLM succeeded.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Literal, Optional, Tuple

import httpx
from pydantic import BaseModel, Field

from backend.generate_data import build_villages
from backend.location_resolver import (
    LocationMatchResult,
    enforce_protected_locations_in_translation,
    load_canonical_locations,
    resolve_canonical_location,
)
from backend.model_provider import _infer_protocol_topic, _infer_resource_kind
from backend.models import EmergencyType, ResourceKind, Severity

InterpreterProvider = Literal["auto", "ollama", "gemini", "local"]

DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
DEFAULT_OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_OLLAMA_TIMEOUT_SEC = float(os.getenv("OLLAMA_TIMEOUT_SEC", "45"))
DEFAULT_GEMINI_TIMEOUT_SEC = float(os.getenv("GEMINI_TIMEOUT_SEC", "25"))

_ALLOWED_EMERGENCY_TYPES = {e.value for e in EmergencyType}
_ALLOWED_SEVERITIES = {s.value for s in Severity}
_ALLOWED_RESOURCE_KINDS = {r.value for r in ResourceKind}
_ALLOWED_LANGUAGES = {"hi", "en", "hinglish", "uncertain"}

_PROTOCOL_TOPICS = (
    "avalanche_burial_window",
    "hypothermia_triage",
    "road_clearance_cascade",
    "shelter_reserve_rule",
    "power_outage_heating",
    "stranded_travellers_evac",
)


class LLMInterpretation(BaseModel):
    """Structured interpretation normalized from Gemini or Ollama JSON output."""

    detected_language: str = "uncertain"
    language_confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    language_uncertain: bool = False
    english_translation: Optional[str] = None
    village_id: str = "UNKNOWN"
    village: str = "Unknown"
    emergency_type: str = EmergencyType.STRANDED_TRAVELLERS.value
    severity: str = Severity.HIGH.value
    people_affected: Optional[int] = Field(default=None, ge=0)
    medical_or_environmental_risks: List[str] = Field(default_factory=list)
    injuries_or_immediate_risks: List[str] = Field(default_factory=list)
    road_or_weather_concerns: List[str] = Field(default_factory=list)
    requested_assistance: str = "Unknown"
    missing_info: List[str] = Field(default_factory=list)
    recommended_resource_kind: str = ResourceKind.RESCUE_VEHICLE.value
    protocol_topic: str = "stranded_travellers_evac"
    summary: str = ""
    interpretation_notes: str = ""


class LLMCallResult(BaseModel):
    """Result envelope tracking which provider actually interpreted the transcript."""

    success: bool
    provider_requested: str
    provider_used: str  # "gemini" | "ollama" | "local"
    model_used: Optional[str] = None
    fallback_used: bool = False
    error_note: Optional[str] = None
    interpretation: Optional[LLMInterpretation] = None


def _get_gemini_api_key() -> Optional[str]:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if key and key.strip():
        return key.strip()
    return None


def _list_ollama_models(base_url: str = DEFAULT_OLLAMA_BASE_URL) -> Tuple[bool, List[str], Optional[str]]:
    try:
        resp = httpx.get(f"{base_url}/api/tags", timeout=2.0)
        resp.raise_for_status()
        data = resp.json()
        raw_models = data.get("models") or []
        names = [str(m.get("name")) for m in raw_models if m.get("name")]
        return True, names, None
    except Exception as exc:
        return False, [], str(exc)


def _pick_default_ollama_model(models: List[str]) -> Optional[str]:
    env_model = os.getenv("OLLAMA_MODEL", "").strip()
    if env_model and env_model in models:
        return env_model
    if env_model:
        return env_model
    if not models:
        return None
    # Prefer multilingual / instruction-strong models over code-only models if available
    for preferred_prefix in (
        "gemma",
        "qwen2.5:",
        "qwen3:",
        "llama3.1",
        "llama3.2",
        "mistral",
        "qwen2.5-coder",
    ):
        for name in models:
            if name.lower().startswith(preferred_prefix):
                return name
    return models[0]


def get_llm_status() -> Dict[str, Any]:
    """Return safe runtime status for Gemini and Ollama without exposing any secrets."""
    gemini_configured = _get_gemini_api_key() is not None
    ollama_reachable, ollama_models, ollama_error = _list_ollama_models()
    ollama_default = _pick_default_ollama_model(ollama_models)

    if ollama_reachable and ollama_models:
        recommended = "ollama"
    elif gemini_configured:
        recommended = "gemini"
    else:
        recommended = "local"

    return {
        "recommended_provider": recommended,
        "gemini": {
            "configured": gemini_configured,
            "default_model": DEFAULT_GEMINI_MODEL,
            "env_var": "GEMINI_API_KEY",
        },
        "ollama": {
            "reachable": ollama_reachable,
            "base_url": DEFAULT_OLLAMA_BASE_URL,
            "models": ollama_models,
            "default_model": ollama_default,
            "error": ollama_error if not ollama_reachable else None,
        },
        "local": {
            "available": True,
            "description": "Deterministic local emergency lexicon (zero external calls)",
        },
    }


def _build_system_prompt() -> str:
    canonical = load_canonical_locations()
    village_lines = ", ".join(f"{v['id']}={v['name']}" for v in canonical.villages)
    shelter_lines = ", ".join(
        f"{s['id']}={s['name']} ({s['village']})" for s in canonical.shelters
    )
    protected_lines = ", ".join(canonical.protected_names)
    return (
        "You are an emergency distress message interpreter for Vigilance, a winter mountain "
        "district control-room simulation.\n"
        "You receive a caller's verbatim transcript in English, Hindi (Devanagari), or Hinglish "
        "(mixed Hindi-English in Latin script).\n\n"
        "Your job is ONLY to interpret the message and return a single valid JSON object. "
        "Never invent facts that are not explicitly stated or strongly implied by the words.\n"
        "PROTECTED LOCATION ENTITIES (CRITICAL RULE):\n"
        "- NEVER translate proper location names literally (for example, 'सूर्य टॉप' / 'Surya Top' "
        "MUST stay 'Surya Top' and NEVER become 'sun tunnel', 'sun top', or 'sun peak'; "
        "'Meghdoot Valley' MUST stay 'Meghdoot Valley' and NEVER become 'cloud messenger valley').\n"
        "- Keep the exact canonical English spelling for all protected district villages, shelters, "
        "roads, and landmarks inside `english_translation` and `summary`, while translating the "
        "surrounding Hindi/Hinglish sentence into natural English.\n"
        "- If the transcript has an ambiguous or low-confidence variation of a location name, do NOT "
        "guess: set village_id='UNKNOWN', village='Unknown', include 'location' in missing_info, "
        "and explain the ambiguity in interpretation_notes.\n"
        "- If no district village is mentioned, set village_id='UNKNOWN' and village='Unknown', "
        "and include 'location' in missing_info.\n"
        "- If the number of affected people is not stated, set people_affected=null and include "
        "'people_affected' in missing_info.\n"
        "- If requested assistance is not explicitly stated, set requested_assistance='Unknown'.\n\n"
        f"Protected location names (preserve exact wording): {protected_lines}\n"
        f"Known district villages: {village_lines}\n"
        f"Known district shelters: {shelter_lines}\n"
        f"Allowed emergency_type values: {sorted(_ALLOWED_EMERGENCY_TYPES)}\n"
        f"Allowed severity values: {sorted(_ALLOWED_SEVERITIES)}\n"
        f"Allowed recommended_resource_kind values: {sorted(_ALLOWED_RESOURCE_KINDS)}\n"
        f"Allowed protocol_topic values: {list(_PROTOCOL_TOPICS)}\n"
        "Allowed detected_language values: ['hi', 'en', 'hinglish', 'uncertain']\n\n"
        "Return ONLY JSON matching this exact schema (no markdown fences, no extra prose):\n"
        "{\n"
        '  "detected_language": "hi | en | hinglish | uncertain",\n'
        '  "language_confidence": 0.0,\n'
        '  "language_uncertain": false,\n'
        '  "english_translation": "Faithful English translation preserving exact meaning and protected location names",\n'
        '  "village_id": "V01..V12 or UNKNOWN",\n'
        '  "village": "Exact village name or Unknown",\n'
        '  "emergency_type": "one allowed emergency_type",\n'
        '  "severity": "CRITICAL | HIGH | MEDIUM | LOW",\n'
        '  "people_affected": 1,\n'
        '  "injuries_or_immediate_risks": ["short factual strings"],\n'
        '  "medical_or_environmental_risks": ["short factual strings"],\n'
        '  "road_or_weather_concerns": ["short factual strings"],\n'
        '  "requested_assistance": "Explicit assistance requested by caller or Unknown",\n'
        '  "missing_info": ["location", "people_affected"],\n'
        '  "recommended_resource_kind": "one allowed resource kind",\n'
        '  "protocol_topic": "one allowed protocol_topic",\n'
        '  "summary": "Concise 1-sentence dispatcher incident note in English",\n'
        '  "interpretation_notes": "Any caveats or ambiguity in the caller message"\n'
        "}"
    )


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Model output did not contain a valid JSON object.")


def _normalize_interpretation(
    raw: Dict[str, Any],
    *,
    original_transcript: str,
    village_hint: Optional[str] = None,
) -> LLMInterpretation:
    canonical = load_canonical_locations()
    villages = build_villages()
    by_id = {v.id.upper(): v for v in villages}
    by_name = {v.name.lower(): v for v in villages}

    # Resolve canonical location (exact, confident STT/Devanagari variation, or uncertain flag)
    loc_match: LocationMatchResult = resolve_canonical_location(
        original_transcript,
        village_hint=village_hint,
        canonical=canonical,
    )

    # Strict village grounding — never allow hallucinated village names
    raw_vid = str(raw.get("village_id") or "").strip().upper()
    raw_vname = str(raw.get("village") or "").strip()
    model_matched = by_id.get(raw_vid) or by_name.get(raw_vname.lower())

    if loc_match.village_id != "UNKNOWN" and not loc_match.uncertain:
        matched = by_id.get(loc_match.village_id.upper()) or model_matched
    elif loc_match.uncertain:
        # Low-confidence STT variation: only trust model match if exact text appears or hint matches
        matched = (
            model_matched
            if (
                model_matched is not None
                and model_matched.name.lower() in original_transcript.lower()
            )
            else None
        )
    else:
        matched = model_matched
        if matched is None:
            combined_lower = f"{original_transcript} {raw.get('english_translation') or ''}".lower()
            for v in villages:
                if v.name.lower() in combined_lower or v.id.lower() in combined_lower:
                    matched = v
                    break

    village_id = matched.id if matched else "UNKNOWN"
    village_name = matched.name if matched else "Unknown"

    # Normalize language
    lang = str(raw.get("detected_language") or "uncertain").strip().lower()
    if lang not in _ALLOWED_LANGUAGES:
        lang = "uncertain"
    try:
        conf = max(0.0, min(1.0, float(raw.get("language_confidence", 0.7))))
    except (TypeError, ValueError):
        conf = 0.5
    lang_uncertain = bool(raw.get("language_uncertain", lang == "uncertain"))
    if lang == "uncertain":
        lang_uncertain = True

    # Normalize emergency type & severity
    raw_etype = str(raw.get("emergency_type") or "").strip().lower()
    etype = (
        raw_etype
        if raw_etype in _ALLOWED_EMERGENCY_TYPES
        else EmergencyType.STRANDED_TRAVELLERS.value
    )
    raw_sev = str(raw.get("severity") or "").strip().upper()
    severity = raw_sev if raw_sev in _ALLOWED_SEVERITIES else Severity.HIGH.value

    # Normalize people_affected conservatively
    raw_people = raw.get("people_affected")
    people_affected: Optional[int]
    if raw_people is None or raw_people == "":
        people_affected = None
    else:
        try:
            val = int(raw_people)
            people_affected = val if val >= 0 else None
        except (TypeError, ValueError):
            people_affected = None

    # Normalize missing info list
    missing_raw = raw.get("missing_info")
    missing_info = (
        [str(x).strip() for x in missing_raw if str(x).strip()]
        if isinstance(missing_raw, list)
        else []
    )
    if matched is None and "location" not in missing_info:
        missing_info.append("location")
    if matched is not None and "location" in missing_info:
        missing_info = [m for m in missing_info if m != "location"]
    if people_affected is None and "people_affected" not in missing_info:
        missing_info.append("people_affected")

    # Normalize recommended resource kind & protocol topic
    raw_rec = str(raw.get("recommended_resource_kind") or "").strip().lower()
    if raw_rec in _ALLOWED_RESOURCE_KINDS:
        rec_kind = raw_rec
    else:
        rec_kind = _infer_resource_kind(
            EmergencyType(etype),
            f"{original_transcript} {raw.get('english_translation') or ''}",
            Severity(severity),
        ).value

    raw_proto = str(raw.get("protocol_topic") or "").strip().lower()
    proto_topic = (
        raw_proto if raw_proto in _PROTOCOL_TOPICS else _infer_protocol_topic(EmergencyType(etype))
    )

    # Normalize translation & enforce protected Vigilance place names
    eng_tx = raw.get("english_translation")
    if eng_tx is not None:
        eng_tx = str(eng_tx).strip() or None
    if lang == "en" and not eng_tx:
        eng_tx = original_transcript.strip()

    effective_loc_match = (
        loc_match
        if (loc_match.village_id != "UNKNOWN" or loc_match.uncertain)
        else (
            LocationMatchResult(
                village_id=village_id,
                village=village_name,
                confidence=0.9,
                uncertain=False,
            )
            if village_id != "UNKNOWN"
            else None
        )
    )
    eng_tx = enforce_protected_locations_in_translation(
        eng_tx,
        location_match=effective_loc_match,
        canonical=canonical,
    )

    med_risks = [
        str(x).strip()
        for x in (raw.get("medical_or_environmental_risks") or [])
        if str(x).strip()
    ]
    inj_risks = [
        str(x).strip()
        for x in (raw.get("injuries_or_immediate_risks") or [])
        if str(x).strip()
    ]
    risks = inj_risks or med_risks
    if not inj_risks and med_risks:
        inj_risks = list(med_risks)
    if not med_risks and inj_risks:
        med_risks = list(inj_risks)

    concerns = [
        str(x).strip()
        for x in (raw.get("road_or_weather_concerns") or [])
        if str(x).strip()
    ]

    raw_assist = str(raw.get("requested_assistance") or "").strip()
    requested_assistance = raw_assist if raw_assist else "Unknown"

    summary = str(raw.get("summary") or "").strip()
    if summary:
        summary = (
            enforce_protected_locations_in_translation(
                summary,
                location_match=effective_loc_match,
                canonical=canonical,
            )
            or summary
        )
    if not summary:
        loc_text = village_name if village_id != "UNKNOWN" else "unknown location"
        summary = f"{severity} {etype.replace('_', ' ')} at {loc_text}"

    notes = str(raw.get("interpretation_notes") or "").strip()
    if loc_match.uncertain and village_id == "UNKNOWN":
        notes = f"{notes} {loc_match.reason}".strip()

    return LLMInterpretation(
        detected_language=lang,
        language_confidence=round(conf, 2),
        language_uncertain=lang_uncertain,
        english_translation=eng_tx,
        village_id=village_id,
        village=village_name,
        emergency_type=etype,
        severity=severity,
        people_affected=people_affected,
        medical_or_environmental_risks=med_risks,
        injuries_or_immediate_risks=inj_risks,
        road_or_weather_concerns=concerns,
        requested_assistance=requested_assistance,
        missing_info=missing_info,
        recommended_resource_kind=rec_kind,
        protocol_topic=proto_topic,
        summary=summary,
        interpretation_notes=notes,
    )


def _call_ollama(
    transcript: str,
    *,
    selected_language: str,
    village_hint: Optional[str],
    model: Optional[str],
) -> Tuple[str, Dict[str, Any]]:
    reachable, installed, err = _list_ollama_models()
    if not reachable:
        raise RuntimeError(f"Ollama server unreachable at {DEFAULT_OLLAMA_BASE_URL}: {err}")
    chosen_model = (model or "").strip() or _pick_default_ollama_model(installed)
    if not chosen_model:
        raise RuntimeError("No Ollama models installed locally. Run e.g. `ollama pull llama3.2:1b`.")

    canonical = load_canonical_locations()
    loc_match = resolve_canonical_location(
        transcript,
        village_hint=village_hint,
        canonical=canonical,
    )
    user_payload: Dict[str, Any] = {
        "original_transcript": transcript,
        "caller_selected_language": selected_language,
        "optional_village_hint": village_hint or None,
        "protected_entities": canonical.protected_names,
    }
    if loc_match.village_id != "UNKNOWN" and not loc_match.uncertain:
        user_payload["matched_protected_location"] = {
            "village_id": loc_match.village_id,
            "canonical_name": loc_match.village,
            "matched_text": loc_match.matched_span,
            "instruction": (
                f"Preserve '{loc_match.village}' verbatim in english_translation; "
                "do NOT translate it literally."
            ),
        }
    elif loc_match.uncertain:
        user_payload["ambiguous_location_note"] = loc_match.reason

    user_prompt = json.dumps(user_payload, ensure_ascii=False)

    resp = httpx.post(
        f"{DEFAULT_OLLAMA_BASE_URL}/api/chat",
        json={
            "model": chosen_model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": _build_system_prompt()},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=DEFAULT_OLLAMA_TIMEOUT_SEC,
    )
    resp.raise_for_status()
    payload = resp.json()
    content = ((payload.get("message") or {}).get("content")) or ""
    if not content:
        raise ValueError("Ollama returned an empty message content.")
    return chosen_model, _extract_json_object(content)


def _call_gemini(
    transcript: str,
    *,
    selected_language: str,
    village_hint: Optional[str],
    model: Optional[str],
) -> Tuple[str, Dict[str, Any]]:
    api_key = _get_gemini_api_key()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set on the backend environment. Set GEMINI_API_KEY before starting the server."
        )
    chosen_model = (model or "").strip() or DEFAULT_GEMINI_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent"

    canonical = load_canonical_locations()
    user_prompt = json.dumps(
        {
            "original_transcript": transcript,
            "caller_selected_language": selected_language,
            "optional_village_hint": village_hint or None,
            "protected_entities": canonical.protected_names,
        },
        ensure_ascii=False,
    )

    resp = httpx.post(
        url,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={
            "systemInstruction": {"parts": [{"text": _build_system_prompt()}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        },
        timeout=DEFAULT_GEMINI_TIMEOUT_SEC,
    )
    resp.raise_for_status()
    payload = resp.json()
    candidates = payload.get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    text = "".join(str(p.get("text") or "") for p in parts).strip()
    if not text:
        raise ValueError("Gemini returned an empty response.")
    return chosen_model, _extract_json_object(text)


def interpret_transcript_with_llm(
    transcript: str,
    *,
    selected_language: str = "auto",
    village_hint: Optional[str] = None,
    provider: InterpreterProvider = "auto",
    model: Optional[str] = None,
) -> LLMCallResult:
    """Interpret a Hindi, English, or Hinglish transcript with Gemini API or local Ollama.

    Never fabricates LLM success: if the requested provider fails or is unavailable,
    returns `success=False`, `fallback_used=True`, and a clear `error_note` so the caller
    can fall back transparently to the deterministic local lexicon.
    """
    cleaned = transcript.strip()
    if not cleaned:
        return LLMCallResult(
            success=False,
            provider_requested=provider,
            provider_used="local",
            fallback_used=True,
            error_note="Empty transcript.",
        )

    if provider == "local":
        return LLMCallResult(
            success=False,
            provider_requested="local",
            provider_used="local",
            fallback_used=False,
            error_note="Caller selected local deterministic lexicon.",
        )

    candidates: List[str]
    if provider == "auto":
        status = get_llm_status()
        candidates = []
        if status["ollama"]["reachable"] and status["ollama"]["models"]:
            candidates.append("ollama")
        if status["gemini"]["configured"]:
            candidates.append("gemini")
        if not candidates:
            return LLMCallResult(
                success=False,
                provider_requested="auto",
                provider_used="local",
                fallback_used=True,
                error_note=(
                    "Neither a reachable local Ollama instance nor GEMINI_API_KEY was detected; "
                    "using deterministic local emergency lexicon fallback."
                ),
            )
    else:
        candidates = [provider]

    errors: List[str] = []
    for candidate in candidates:
        try:
            if candidate == "gemini":
                used_model, raw_json = _call_gemini(
                    cleaned,
                    selected_language=selected_language,
                    village_hint=village_hint,
                    model=model if provider == "gemini" else None,
                )
            elif candidate == "ollama":
                used_model, raw_json = _call_ollama(
                    cleaned,
                    selected_language=selected_language,
                    village_hint=village_hint,
                    model=model if provider == "ollama" else None,
                )
            else:
                continue

            normalized = _normalize_interpretation(
                raw_json,
                original_transcript=cleaned,
                village_hint=village_hint,
            )
            return LLMCallResult(
                success=True,
                provider_requested=provider,
                provider_used=candidate,
                model_used=used_model,
                fallback_used=False,
                interpretation=normalized,
            )
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")

    return LLMCallResult(
        success=False,
        provider_requested=provider,
        provider_used="local",
        fallback_used=True,
        error_note=(
            f"LLM interpretation unavailable ({'; '.join(errors)}); "
            "fell back transparently to deterministic local lexicon."
        ),
    )
