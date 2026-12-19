"""Unit tests for backend/voice_interpreter.py (Gemini API, Ollama, and fallback)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from backend.voice_interpreter import (
    _normalize_interpretation,
    get_llm_status,
    interpret_transcript_with_llm,
)


def _mock_httpx_response(payload: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_normalize_interpretation_grounds_villages_and_missing_fields():
    raw = {
        "detected_language": "hinglish",
        "language_confidence": 0.93,
        "language_uncertain": False,
        "english_translation": "We are stranded in Surya Top and one patient needs urgent help.",
        "village_id": "V99",  # invalid hallucinated id
        "village": "Fake Fantasy Village",
        "emergency_type": "hypothermia_frostbite",
        "severity": "CRITICAL",
        "people_affected": 1,
        "medical_or_environmental_risks": ["Medical emergency"],
        "road_or_weather_concerns": ["Blocked road"],
        "missing_info": [],
        "recommended_resource_kind": "ambulance",
        "protocol_topic": "hypothermia_triage",
        "summary": "Critical medical emergency at Surya Top",
    }
    norm = _normalize_interpretation(
        raw,
        original_transcript="Hum Surya Top mein phas gaye hain, ek patient hai.",
    )
    # Hallucinated village ignored; grounded strictly to real district village V08
    assert norm.village_id == "V08"
    assert norm.village == "Surya Top"

    # Unknown location stays UNKNOWN and flagged in missing_info
    raw_unknown = dict(raw, village_id="V99", village="Nowhere", english_translation="Need help")
    norm_u = _normalize_interpretation(raw_unknown, original_transcript="Help needed")
    assert norm_u.village_id == "UNKNOWN"
    assert norm_u.village == "Unknown"
    assert "location" in norm_u.missing_info


def test_interpret_with_ollama_success():
    fake_json = json.dumps(
        {
            "detected_language": "hi",
            "language_confidence": 0.97,
            "language_uncertain": False,
            "english_translation": "We are trapped in snow; an elderly person's health is worsening.",
            "village_id": "UNKNOWN",
            "village": "Unknown",
            "emergency_type": "hypothermia_frostbite",
            "severity": "CRITICAL",
            "people_affected": 1,
            "medical_or_environmental_risks": ["Elderly patient deteriorating"],
            "road_or_weather_concerns": ["Trapped in snow"],
            "missing_info": ["location"],
            "recommended_resource_kind": "ambulance",
            "protocol_topic": "hypothermia_triage",
            "summary": "Elderly patient deteriorating in snow (location unknown).",
        }
    )

    with (
        patch(
            "backend.voice_interpreter.httpx.get",
            return_value=_mock_httpx_response({"models": [{"name": "llama3.2:1b"}]}),
        ),
        patch(
            "backend.voice_interpreter.httpx.post",
            return_value=_mock_httpx_response({"message": {"content": fake_json}}),
        ),
    ):
        res = interpret_transcript_with_llm(
            "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।",
            provider="ollama",
            model="llama3.2:1b",
        )

    assert res.success is True
    assert res.provider_used == "ollama"
    assert res.model_used == "llama3.2:1b"
    assert res.fallback_used is False
    assert res.interpretation is not None
    assert res.interpretation.detected_language == "hi"
    assert res.interpretation.severity == "CRITICAL"
    assert res.interpretation.village_id == "UNKNOWN"


def test_interpret_with_gemini_success_and_no_key_exposure(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret-key-not-exposed")
    fake_gemini_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "detected_language": "hinglish",
                                    "language_confidence": 0.94,
                                    "language_uncertain": False,
                                    "english_translation": "We are stranded in the village, road is blocked, one patient needs urgent help.",
                                    "village_id": "V08",
                                    "village": "Surya Top",
                                    "emergency_type": "hypothermia_frostbite",
                                    "severity": "CRITICAL",
                                    "people_affected": 1,
                                    "medical_or_environmental_risks": ["Patient needs urgent help"],
                                    "road_or_weather_concerns": ["Road blocked"],
                                    "missing_info": [],
                                    "recommended_resource_kind": "ambulance",
                                    "protocol_topic": "hypothermia_triage",
                                    "summary": "Critical patient stranded at Surya Top with blocked road.",
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    with (
        patch(
            "backend.voice_interpreter.httpx.get",
            return_value=_mock_httpx_response({"models": []}),
        ),
        patch(
            "backend.voice_interpreter.httpx.post",
            return_value=_mock_httpx_response(fake_gemini_resp),
        ) as mock_post,
    ):
        status = get_llm_status()
        assert status["gemini"]["configured"] is True
        assert "test-secret-key-not-exposed" not in json.dumps(status)

        res = interpret_transcript_with_llm(
            "Hum Surya Top gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye.",
            provider="gemini",
        )

    assert res.success is True
    assert res.provider_used == "gemini"
    assert res.fallback_used is False
    assert res.interpretation is not None
    assert res.interpretation.village_id == "V08"
    # Verify API key is passed in server-side header, never in URL query string
    called_url = mock_post.call_args.args[0]
    called_headers = mock_post.call_args.kwargs["headers"]
    assert "test-secret-key-not-exposed" not in called_url
    assert called_headers["x-goog-api-key"] == "test-secret-key-not-exposed"


def test_interpret_graceful_fallback_when_gemini_key_missing(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    res = interpret_transcript_with_llm("Need help urgently", provider="gemini")
    assert res.success is False
    assert res.provider_used == "local"
    assert res.fallback_used is True
    assert "GEMINI_API_KEY" in (res.error_note or "")
