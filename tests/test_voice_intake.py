"""Tests for modular voice intake, language detection, translation, and Cedar integration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend import handlers
from backend.db import InMemoryDynamoStore
from backend.local_server import app
from backend.seed import seed_store
from backend.voice_intake import (
    VoiceIntakeRequest,
    detect_language,
    extract_voice_signals,
    process_voice_intake,
    translate_to_english,
)

HINDI_SAMPLE = "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।"
ENGLISH_SAMPLE = "We are stranded because of heavy snowfall. One person needs medical assistance."
HINGLISH_SAMPLE = (
    "Hum gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye."
)


def _fresh_store() -> InMemoryDynamoStore:
    store = InMemoryDynamoStore()
    seed_store(store)
    return store


def test_detect_language_supported_and_uncertain():
    hi = detect_language(HINDI_SAMPLE, "auto")
    assert hi.detected_language == "hi"
    assert not hi.uncertain
    assert hi.confidence >= 0.9

    en = detect_language(ENGLISH_SAMPLE, "auto")
    assert en.detected_language == "en"
    assert not en.uncertain

    hinglish = detect_language(HINGLISH_SAMPLE, "auto")
    assert hinglish.detected_language == "hinglish"
    assert not hinglish.uncertain

    uncertain = detect_language("??? 123", "auto")
    assert uncertain.detected_language == "uncertain"
    assert uncertain.uncertain is True


def test_translate_preserves_original_and_handles_hindi_punctuation():
    hi_tx = translate_to_english(HINDI_SAMPLE, "hi")
    assert hi_tx.original_text == HINDI_SAMPLE
    assert hi_tx.status == "translated"
    assert hi_tx.english_translation is not None
    assert "person's health is deteriorating here." in hi_tx.english_translation
    assert "।" not in hi_tx.english_translation

    en_tx = translate_to_english(ENGLISH_SAMPLE, "en")
    assert en_tx.status == "not_needed"
    assert en_tx.english_translation == ENGLISH_SAMPLE

    h_tx = translate_to_english(HINGLISH_SAMPLE, "hinglish")
    assert h_tx.original_text == HINGLISH_SAMPLE
    assert h_tx.status == "translated"
    assert h_tx.english_translation is not None
    assert "road is blocked" in h_tx.english_translation.lower()

    uncertain_tx = translate_to_english("abc", "uncertain")
    assert uncertain_tx.status == "unavailable"
    assert uncertain_tx.english_translation is None


def test_extract_voice_signals_marks_missing_location_unknown():
    hi_ext = extract_voice_signals(
        HINDI_SAMPLE,
        translate_to_english(HINDI_SAMPLE, "hi").english_translation,
    )
    assert hi_ext.village_id == "UNKNOWN"
    assert hi_ext.village == "Unknown"
    assert "location" in hi_ext.missing_info
    assert hi_ext.severity == "CRITICAL"
    assert hi_ext.people_affected == 1
    assert any("elderly" in r.lower() for r in hi_ext.medical_or_environmental_risks)

    en_ext = extract_voice_signals(ENGLISH_SAMPLE, ENGLISH_SAMPLE)
    assert en_ext.village_id == "UNKNOWN"
    assert en_ext.severity == "HIGH"
    assert en_ext.people_affected == 1
    assert any("snow" in r.lower() for r in en_ext.road_or_weather_concerns)


def test_process_voice_intake_runs_cedar_guard_and_replanning():
    # 1. Unknown location + HIGH + no consent -> Cedar LOCATION_CONSENT_REQUIRED DENY
    store_en = _fresh_store()
    res_en = process_voice_intake(
        VoiceIntakeRequest(
            session_id="CALL-EN-1",
            original_transcript=ENGLISH_SAMPLE,
            selected_language="auto",
            location_consent=False,
        ),
        store_en,
    )
    assert res_en["cedar_decision"]["status"] == "DENY"
    assert res_en["cedar_decision"]["policy_id"] == "LOCATION_CONSENT_REQUIRED"
    assert res_en["supervisor_approval_status"] == "human_review_required"
    assert res_en["incident"]["source_message"] == ENGLISH_SAMPLE

    # 2. Unknown location + CRITICAL Hindi -> Cedar PERMIT_SHARE_LOCATION ALLOW, still human_review
    store_hi = _fresh_store()
    res_hi = process_voice_intake(
        VoiceIntakeRequest(
            session_id="CALL-HI-1",
            original_transcript=HINDI_SAMPLE,
            selected_language="hi",
            location_consent=False,
        ),
        store_hi,
    )
    assert res_hi["cedar_decision"]["status"] == "ALLOW"
    assert res_hi["cedar_decision"]["policy_id"] == "PERMIT_SHARE_LOCATION"
    assert res_hi["incident"]["source_message"] == HINDI_SAMPLE
    assert res_hi["incident"]["english_translation"] is not None
    assert res_hi["incident"]["status"] == "human_review"

    # 3. Known village with blocked road -> runs existing dispatch + replan loop & escalates
    store_hg = _fresh_store()
    hg_text = "Hum Surya Top gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye."
    res_hg = process_voice_intake(
        VoiceIntakeRequest(
            session_id="CALL-HG-1",
            original_transcript=hg_text,
            selected_language="hinglish",
        ),
        store_hg,
    )
    assert res_hg["extraction"]["village_id"] == "V08"
    assert res_hg["incident"]["village"] == "Surya Top"
    assert any("ROAD-10" in c for c in res_hg["route_constraints"])
    assert res_hg["cedar_decision"]["status"] == "ESCALATED"
    assert "NO_BLOCKED_ROAD_DISPATCH" in (res_hg["cedar_decision"]["reason"] or "")


def test_http_translate_and_voice_intake_endpoints():
    handlers._DEFAULT_LOCAL_STORE = _fresh_store()
    client = TestClient(app)

    tx_resp = client.post(
        "/translate",
        json={"text": HINGLISH_SAMPLE, "selected_language": "auto"},
    )
    assert tx_resp.status_code == 200
    tx_body = tx_resp.json()
    assert tx_body["language_detection"]["detected_language"] == "hinglish"
    assert tx_body["translation"]["status"] == "translated"

    vi_resp = client.post(
        "/voice-intake",
        json={
            "session_id": "CALL-API-1",
            "channel": "web_mic",
            "capture_method": "microphone_web_speech",
            "original_transcript": HINGLISH_SAMPLE,
            "selected_language": "auto",
            "call_duration_sec": 7.5,
        },
    )
    assert vi_resp.status_code == 200
    vi_body = vi_resp.json()
    inc_id = vi_body["incident_id"]

    # Confirm incident appears in existing /incidents endpoint with separate translation
    inc_resp = client.get("/incidents")
    assert inc_resp.status_code == 200
    matched = [i for i in inc_resp.json()["items"] if i["id"] == inc_id]
    assert len(matched) == 1
    assert matched[0]["source_message"] == HINGLISH_SAMPLE
    assert matched[0]["english_translation"] is not None
    assert matched[0]["session_id"] == "CALL-API-1"

    # Live Bedrock stays disabled and returns 503
    live_resp = client.post(
        "/voice-intake",
        json={
            "session_id": "CALL-LIVE-1",
            "original_transcript": ENGLISH_SAMPLE,
            "mode": "live",
        },
    )
    assert live_resp.status_code == 503


def test_protected_place_names_preserved_across_hindi_english_hinglish_and_triage():
    # Expected Hindi test case
    hi_input = "हम सूर्य टॉप में फंस गए हैं। हमें तुरंत चिकित्सा सहायता चाहिए।"
    hi_det = detect_language(hi_input, "auto")
    assert hi_det.detected_language == "hi"
    hi_tx = translate_to_english(hi_input, "hi")
    assert hi_tx.original_text == hi_input
    assert (
        hi_tx.english_translation
        == "We are trapped at Surya Top. We urgently need medical assistance."
    )

    # Required Hinglish & English test cases
    hg_surya = "Hum Surya Top mein phas gaye hain."
    hg_surya_tx = translate_to_english(hg_surya, "hinglish")
    assert hg_surya_tx.original_text == hg_surya
    assert hg_surya_tx.english_translation == "We are trapped at Surya Top."

    hg_meghdoot = "Meghdoot Valley mein road block hai."
    hg_meghdoot_tx = translate_to_english(hg_meghdoot, "hinglish")
    assert hg_meghdoot_tx.original_text == hg_meghdoot
    assert hg_meghdoot_tx.english_translation == "The road is blocked in Meghdoot Valley."

    en_surya = "We are trapped at Surya Top."
    en_surya_tx = translate_to_english(en_surya, "en")
    assert en_surya_tx.original_text == en_surya
    assert en_surya_tx.english_translation == "We are trapped at Surya Top."

    # Verify translation feeds existing incident extraction and triage pipeline (Hindi -> Surya Top V08)
    store = _fresh_store()
    res = process_voice_intake(
        VoiceIntakeRequest(
            session_id="CALL-SURYA-HI-1",
            capture_method="microphone_whisper",
            original_transcript=hi_input,
            selected_language="hi",
        ),
        store,
    )
    assert res["extraction"]["village_id"] == "V08"
    assert res["extraction"]["village"] == "Surya Top"
    assert res["translation"]["original_text"] == hi_input
    assert (
        res["translation"]["english_translation"]
        == "We are trapped at Surya Top. We urgently need medical assistance."
    )
    assert res["incident"]["source_message"] == hi_input
    assert res["incident"]["village"] == "Surya Top"
    assert any("ROAD-10" in c for c in res["route_constraints"])
    assert res["cedar_decision"]["status"] == "ESCALATED"

    # Verify ambiguous STT variation escalates to human_review instead of guessing
    store_ambig = _fresh_store()
    ambig_res = process_voice_intake(
        VoiceIntakeRequest(
            session_id="CALL-AMBIG-1",
            capture_method="microphone_whisper",
            original_transcript="We are trapped near Surajpur ridge.",
            selected_language="en",
        ),
        store_ambig,
    )
    assert ambig_res["extraction"]["village_id"] == "UNKNOWN"
    assert ambig_res["extraction"]["village"] == "Unknown"
    assert "location" in ambig_res["extraction"]["missing_info"]
    assert ambig_res["incident"]["status"] == "human_review"
    assert "Ambiguous location variation" in ambig_res["incident"]["review_reason"]
