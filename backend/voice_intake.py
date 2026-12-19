"""Modular voice intake, language detection, and translation services for Vigilance.

Designed with independent stages so browser Web Speech API, Exotel, Plivo, or
other telephony/STT/translation providers can be swapped without changing triage
or Cedar authorization logic.

Simulation only — does not connect to telephone networks or emergency services.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from backend.agent import (
    SEVERITY_RANK,
    VigilanceToolkit,
    _write_human_review_audit,
    run_dispatch_with_replanning,
)
from backend.generate_data import build_villages
from backend.guard import (
    ActingRole,
    ActionProposal,
    GuardAction,
    StoreType,
    evaluate_and_execute_guard,
)
from backend.location_resolver import (
    enforce_protected_locations_in_translation,
    load_canonical_locations,
    resolve_canonical_location,
)
from backend.model_provider import (
    LiveBedrockDisabledError,
    ModelMode,
    VigilanceModelProvider,
    _infer_protocol_topic,
    _infer_resource_kind,
)
from backend.models import EmergencyType, ResourceKind, Severity
from backend.operations import get_protocol
from backend.voice_interpreter import (
    InterpreterProvider,
    interpret_transcript_with_llm,
)

SUPPORTED_LANGUAGES = ("hi", "en", "hinglish")

_HINGLISH_MARKERS = {
    "hum",
    "ham",
    "gaon",
    "mein",
    "me",
    "phas",
    "fasa",
    "gaye",
    "hain",
    "hai",
    "aur",
    "ek",
    "ko",
    "chahiye",
    "baraf",
    "bina",
    "band",
    "jaldi",
    "bachao",
    "bhai",
    "dada",
    "ji",
    "nahi",
    "ho",
    "raha",
    "rahi",
    "rahe",
    "madad",
    "bhejo",
    "khatam",
    "pahad",
    "gaadi",
    "log",
    "yahan",
    "tabiyat",
    "kharab",
    "beemar",
    "behos",
    "thandi",
    "rasta",
}

_ENGLISH_MARKERS = {
    "we",
    "are",
    "stranded",
    "because",
    "of",
    "heavy",
    "snowfall",
    "one",
    "person",
    "needs",
    "medical",
    "assistance",
    "help",
    "urgent",
    "sos",
    "road",
    "blocked",
    "avalanche",
    "trapped",
    "people",
    "shelter",
    "power",
    "outage",
    "freezing",
    "ambulance",
    "helicopter",
    "patient",
    "please",
    "injured",
    "cold",
}

# Deterministic phrase & lexical translation table for Hindi & Hinglish mountain emergencies.
# Ordered longest-phrase-first so multi-word idioms translate naturally without inventing facts.
_PHRASE_REPLACEMENTS: Tuple[Tuple[str, str], ...] = (
    ("हम बर्फ में फंस गए हैं", "We are stranded in the snow"),
    ("हमें तुरंत चिकित्सा सहायता चाहिए", "we urgently need medical assistance"),
    ("तुरंत चिकित्सा सहायता चाहिए", "urgently need medical assistance"),
    ("चिकित्सा सहायता चाहिए", "need medical assistance"),
    ("यहाँ एक बुजुर्ग की तबीयत खराब हो रही है", "an elderly person's health is deteriorating here"),
    ("एक बुजुर्ग की तबीयत खराब हो रही है", "an elderly person's health is deteriorating"),
    ("बुजुर्ग की तबीयत खराब हो रही है", "an elderly person's health is deteriorating"),
    ("तबीयत खराब हो रही है", "health is deteriorating"),
    ("तबीयत खराब है", "is unwell"),
    ("भारी बर्फबारी से रास्ता बंद हो गया है", "the road is blocked due to heavy snowfall"),
    ("रास्ता पूरी तरह बंद है", "the road is completely blocked"),
    ("रास्ता बंद है", "the road is blocked"),
    ("हिमस्खलन हुआ है", "an avalanche has occurred"),
    ("मदद भेजें", "please send help"),
    ("एंबुलेंस चाहिए", "need an ambulance"),
    ("हेलीकॉप्टर चाहिए", "need a helicopter"),
    ("बिजली गुल है", "power is out"),
    ("hum gaon mein phas gaye hain", "We are stranded in the village"),
    ("gaon mein phas gaye hain", "are stranded in the village"),
    ("mein phas gaye hain", "are trapped at"),
    ("phas gaye hain", "are stranded"),
    ("mein road block hai", "has a blocked road"),
    ("road block hai", "the road is blocked"),
    ("aur ek patient ko urgent help chahiye", "and one patient needs urgent help"),
    ("patient ko urgent help chahiye", "a patient needs urgent help"),
    ("urgent help chahiye", "needs urgent help"),
    ("jaldi madad bhejo", "send help quickly"),
    ("jaldi bhejo", "send quickly"),
    ("baraf mein phanse hain", "are trapped in snow"),
    ("bina helicopter evacuation nahi ho payega", "evacuation is not possible without a helicopter"),
    ("road poori tarah band hai", "the road is completely blocked"),
)

_TOKEN_TRANSLATIONS: Dict[str, str] = {
    # Hindi (Devanagari)
    "हम": "we",
    "हमें": "we",
    "तुरंत": "urgently",
    "चिकित्सा": "medical",
    "सहायता": "assistance",
    "लोग": "people",
    "बर्फ": "snow",
    "बर्फबारी": "snowfall",
    "में": "in",
    "फंस": "stranded",
    "फंसे": "trapped",
    "गए": "are",
    "हैं": "",
    "है": "is",
    "यहाँ": "here",
    "एक": "one",
    "बुजुर्ग": "elderly person",
    "की": "of",
    "तबीयत": "health",
    "खराब": "poor",
    "हो": "getting",
    "रही": "",
    "रहे": "",
    "और": "and",
    "मदद": "help",
    "चाहिए": "needed",
    "रास्ता": "road",
    "बंद": "blocked",
    "गांव": "village",
    "बिजली": "power",
    "नहीं": "not",
    "जल्दी": "urgently",
    "भेजें": "send",
    "सैलानी": "tourists",
    "बच्चे": "children",
    "बेहोश": "unconscious",
    "ठंड": "cold",
    "सुन्न": "numb",
    # Hinglish (Latin)
    "hum": "we",
    "ham": "we",
    "gaon": "village",
    "mein": "in",
    "me": "in",
    "phas": "stranded",
    "phanse": "trapped",
    "fasa": "trapped",
    "gaye": "are",
    "hain": "",
    "hai": "is",
    "road": "road",
    "block": "blocked",
    "band": "blocked",
    "aur": "and",
    "ek": "one",
    "patient": "patient",
    "ko": "",
    "urgent": "urgent",
    "help": "help",
    "chahiye": "needs",
    "madad": "help",
    "jaldi": "urgently",
    "bhejo": "send",
    "baraf": "snow",
    "pahad": "mountain",
    "bijli": "power",
    "nahi": "not",
    "bhai": "",
    "bachao": "rescue",
    "unconscious": "unconscious",
    "severe": "severe",
    "hypothermia": "hypothermia",
    "frostbite": "frostbite",
    "helicopter": "helicopter",
    "ambulance": "ambulance",
    "avalanche": "avalanche",
    "evacuation": "evacuation",
    "yahan": "here",
    "log": "people",
}


class LanguageDetectionResult(BaseModel):
    detected_language: str  # "hi" | "en" | "hinglish" | "uncertain"
    confidence: float = Field(..., ge=0.0, le=1.0)
    uncertain: bool = False
    reason: str
    provider: str = "local_script_lexical_detector"


class TranslationResult(BaseModel):
    original_text: str
    english_translation: Optional[str] = None
    source_language: str
    status: str  # "translated" | "not_needed" | "partial" | "unavailable" | "error"
    provider: str = "local_emergency_phrase_translator"
    note: Optional[str] = None


class VoiceExtractionResult(BaseModel):
    village_id: str = "UNKNOWN"
    village: str = "Unknown"
    emergency_type: str
    severity: str
    people_affected: Optional[int] = None
    medical_or_environmental_risks: List[str] = Field(default_factory=list)
    injuries_or_immediate_risks: List[str] = Field(default_factory=list)
    road_or_weather_concerns: List[str] = Field(default_factory=list)
    requested_assistance: str = "Unknown"
    missing_info: List[str] = Field(default_factory=list)
    recommended_resource_kind: str
    protocol_topic: str


class TranslateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    selected_language: str = "auto"
    village_hint: Optional[str] = None
    provider: InterpreterProvider = Field(default="auto")
    model: Optional[str] = Field(default=None, max_length=120)


class VoiceIntakeRequest(BaseModel):
    session_id: str = Field(..., min_length=2, max_length=100)
    channel: str = Field(default="web_mic")
    capture_method: str = Field(default="microphone_whisper")
    original_transcript: str = Field(..., min_length=1, max_length=2000)
    english_translation: Optional[str] = Field(default=None, max_length=2000)
    selected_language: str = Field(default="auto")
    whisper_language: Optional[str] = None
    whisper_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    call_duration_sec: float = Field(default=0.0, ge=0.0)
    call_started_at: Optional[str] = None
    location_consent: bool = False
    caller_verified: bool = False
    village_hint: Optional[str] = None
    caller_ref_masked: Optional[str] = None
    mode: Optional[ModelMode] = None
    interpreter_provider: InterpreterProvider = Field(default="auto")
    interpreter_model: Optional[str] = Field(default=None, max_length=120)


class VoiceVerifyRequest(BaseModel):
    incident_id: str = Field(..., min_length=3, max_length=100)
    confirmed_village: Optional[str] = None
    confirmed_people_affected: Optional[int] = Field(default=None, ge=0)
    location_consent: Optional[bool] = None
    notes: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def detect_language(text: str, selected_language: str = "auto") -> LanguageDetectionResult:
    """Detect Hindi, English, or Hinglish without guessing when signals are ambiguous."""
    cleaned = text.strip()
    if not cleaned:
        return LanguageDetectionResult(
            detected_language="uncertain",
            confidence=0.0,
            uncertain=True,
            reason="Empty transcript.",
        )

    devanagari_chars = len(re.findall(r"[\u0900-\u097F]", cleaned))
    latin_words = re.findall(r"[A-Za-z]+", cleaned.lower())
    total_tokens = max(1, len(re.findall(r"[\w\u0900-\u097F]+", cleaned)))

    hinglish_hits = sum(1 for w in latin_words if w in _HINGLISH_MARKERS)
    english_hits = sum(1 for w in latin_words if w in _ENGLISH_MARKERS)

    if selected_language in SUPPORTED_LANGUAGES:
        # Compute confidence honestly even when the caller chose the language manually
        if selected_language == "hi":
            conf = 0.96 if devanagari_chars >= 4 else 0.72
        elif selected_language == "hinglish":
            conf = 0.92 if hinglish_hits >= 2 else 0.75
        else:
            conf = 0.94 if (devanagari_chars == 0 and english_hits >= 2) else 0.76
        return LanguageDetectionResult(
            detected_language=selected_language,
            confidence=round(conf, 2),
            uncertain=False,
            reason=f"Caller selected language '{selected_language}' (signals verified).",
        )

    # Automatic detection
    if devanagari_chars >= 4 and hinglish_hits == 0 and len(latin_words) <= 2:
        return LanguageDetectionResult(
            detected_language="hi",
            confidence=0.95,
            uncertain=False,
            reason="Detected Devanagari script markers consistent with Hindi.",
        )

    if devanagari_chars >= 3 and len(latin_words) >= 3:
        return LanguageDetectionResult(
            detected_language="hinglish",
            confidence=0.86,
            uncertain=False,
            reason="Detected mixed Devanagari and Latin words (Hinglish).",
        )

    if hinglish_hits >= 2:
        conf = min(0.95, 0.72 + 0.04 * hinglish_hits)
        return LanguageDetectionResult(
            detected_language="hinglish",
            confidence=round(conf, 2),
            uncertain=False,
            reason=f"Detected {hinglish_hits} Hinglish lexical markers in Latin script.",
        )

    if english_hits >= 2 and hinglish_hits == 0 and devanagari_chars == 0:
        conf = min(0.96, 0.75 + 0.04 * english_hits)
        return LanguageDetectionResult(
            detected_language="en",
            confidence=round(conf, 2),
            uncertain=False,
            reason=f"Detected {english_hits} English emergency/lexical markers.",
        )

    if len(latin_words) >= 4 and devanagari_chars == 0 and hinglish_hits == 0:
        return LanguageDetectionResult(
            detected_language="en",
            confidence=0.68,
            uncertain=True,
            reason="Latin script without strong emergency or Hindi markers; language confidence is low.",
        )

    return LanguageDetectionResult(
        detected_language="uncertain",
        confidence=0.35 if total_tokens > 0 else 0.0,
        uncertain=True,
        reason="Mixed or insufficient language signals; caller confirmation recommended.",
    )


def translate_to_english(text: str, source_language: str) -> TranslationResult:
    """Translate Hindi or Hinglish transcripts into English without fabricating unknown content."""
    cleaned = text.strip()
    if not cleaned:
        return TranslationResult(
            original_text=text,
            english_translation=None,
            source_language=source_language,
            status="unavailable",
            note="Cannot translate an empty transcript.",
        )

    if source_language == "en":
        protected_en = enforce_protected_locations_in_translation(
            cleaned,
            location_match=resolve_canonical_location(cleaned),
        )
        return TranslationResult(
            original_text=cleaned,
            english_translation=protected_en,
            source_language="en",
            status="not_needed",
            note="Original speech is already in English.",
        )

    if source_language == "uncertain":
        return TranslationResult(
            original_text=cleaned,
            english_translation=None,
            source_language="uncertain",
            status="unavailable",
            note="Language detection is uncertain; select Hindi, English, or Hinglish to translate.",
        )

    # 0. Protect canonical Vigilance place names (and confident Devanagari/STT matches)
    #    before running lexical translation so proper nouns are never translated literally.
    canonical = load_canonical_locations()
    loc_match = resolve_canonical_location(cleaned, canonical=canonical)
    working = cleaned
    placeholder_map: Dict[str, str] = {}
    phrase_matched = False

    if (
        loc_match.village != "Unknown"
        and not loc_match.uncertain
        and loc_match.matched_span
    ):
        placeholder = "VIGILANCELOC0"
        placeholder_map[placeholder] = loc_match.village
        span_pat = re.compile(re.escape(loc_match.matched_span), re.IGNORECASE)
        working = span_pat.sub(placeholder, working, count=1)

    for idx, pname in enumerate(sorted(canonical.protected_names, key=len, reverse=True), start=1):
        pat = re.compile(rf"(?<!\w){re.escape(pname)}(?!\w)", re.IGNORECASE)
        if pat.search(working):
            ph = f"VIGILANCELOC{idx}"
            placeholder_map[ph] = pname
            working = pat.sub(ph, working)

    # Location-aware Hindi/Hinglish sentence templates (around protected placeholders)
    loc_patterns: Tuple[Tuple[str, str], ...] = (
        (r"हम\s+(VIGILANCELOC\d+)\s+में\s+फंस\s+गए\s+हैं", r"We are trapped at \1"),
        (r"\bhum\s+(VIGILANCELOC\d+)\s+mein\s+phas\s+gaye\s+hain\b", r"We are trapped at \1"),
        (r"\b(VIGILANCELOC\d+)\s+mein\s+road\s+block\s+hai\b", r"The road is blocked in \1"),
    )
    for pat_str, repl in loc_patterns:
        new_working, count = re.subn(pat_str, repl, working, flags=re.IGNORECASE)
        if count > 0:
            working = new_working
            phrase_matched = True

    # 1. Apply exact/multi-word emergency phrase matches next
    for src, tgt in _PHRASE_REPLACEMENTS:
        if src in working:
            working = working.replace(src, tgt)
            phrase_matched = True
        elif src.lower() in working.lower():
            working = re.sub(re.escape(src), tgt, working, flags=re.IGNORECASE)
            phrase_matched = True

    # 2. Translate remaining Hindi/Hinglish tokens conservatively
    # Preserve English contractions/possessives (e.g. "person's") and treat danda (।/॥) as punctuation.
    raw_tokens = re.findall(
        r"VIGILANCELOC\d+|[A-Za-z]+(?:'[A-Za-z]+)*|[\u0900-\u0963\u0966-\u097F]+|\d+|[।॥]+|[^\w\s\u0900-\u097F]+",
        working,
    )
    translated_parts: List[str] = []
    untranslated_non_ascii = 0
    total_word_tokens = 0

    for tok in raw_tokens:
        if tok in placeholder_map:
            translated_parts.append(tok)
            total_word_tokens += 1
            continue
        if tok in ("।", "॥"):
            translated_parts.append(".")
            continue
        if re.fullmatch(r"[^\w\s\u0900-\u097F]+", tok):
            translated_parts.append(tok)
            continue

        total_word_tokens += 1
        key = tok.lower()
        if tok in _TOKEN_TRANSLATIONS:
            rep = _TOKEN_TRANSLATIONS[tok]
            if rep:
                translated_parts.append(rep)
        elif key in _TOKEN_TRANSLATIONS:
            rep = _TOKEN_TRANSLATIONS[key]
            if rep:
                translated_parts.append(rep)
        else:
            if re.search(r"[\u0900-\u0963\u0966-\u097F]", tok):
                untranslated_non_ascii += 1
            translated_parts.append(tok)

    # Tidy spacing around punctuation and capitalize sentence starts
    rendered = " ".join(p for p in translated_parts if p != "").strip()
    rendered = re.sub(r"\s+([.,!?])", r"\1", rendered)
    rendered = re.sub(r"\s+'\s+", "'", rendered)
    for ph, canonical_name in placeholder_map.items():
        rendered = rendered.replace(ph, canonical_name)
    if rendered:
        rendered = re.sub(
            r"(^|[.!?]\s+)([a-z])",
            lambda m: m.group(1) + m.group(2).upper(),
            rendered,
        )
    rendered = (
        enforce_protected_locations_in_translation(
            rendered,
            location_match=loc_match,
            canonical=canonical,
        )
        or rendered
    )

    if untranslated_non_ascii > 0 and not phrase_matched and untranslated_non_ascii >= max(1, total_word_tokens // 2):
        return TranslationResult(
            original_text=cleaned,
            english_translation=None,
            source_language=source_language,
            status="unavailable",
            note=(
                "Local rule translator could not reliably translate unrecognized Hindi words; "
                "configure an external translation provider on the backend for open-vocabulary Hindi."
            ),
        )

    if untranslated_non_ascii > 0:
        return TranslationResult(
            original_text=cleaned,
            english_translation=rendered,
            source_language=source_language,
            status="partial",
            note="Partial translation: some domain words were kept verbatim.",
        )

    return TranslationResult(
        original_text=cleaned,
        english_translation=rendered,
        source_language=source_language,
        status="translated",
        note="Translated locally using deterministic emergency lexicon (zero external API keys).",
    )


def _extract_people_count(combined_lower: str) -> Optional[int]:
    digit_match = re.search(r"\b(\d+)\s+(?:people|persons|patients|tourists|travellers|children|log)\b", combined_lower)
    if digit_match:
        return int(digit_match.group(1))
    word_numbers = {
        "one": 1,
        "ek": 1,
        "एक": 1,
        "two": 2,
        "do": 2,
        "दो": 2,
        "three": 3,
        "teen": 3,
        "तीन": 3,
        "four": 4,
        "char": 4,
        "चार": 4,
        "five": 5,
        "paanch": 5,
        "पांच": 5,
        "six": 6,
        "chhah": 6,
        "छह": 6,
    }
    for word, num in word_numbers.items():
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", combined_lower):
            return num
    return None


def extract_voice_signals(
    original_text: str,
    english_text: Optional[str],
    *,
    village_hint: Optional[str] = None,
) -> VoiceExtractionResult:
    """Extract incident fields conservatively from transcript; mark missing fields unknown."""
    combined = f"{original_text} {english_text or ''}".strip()
    lower = combined.lower()

    loc_match = resolve_canonical_location(combined, village_hint=village_hint)
    village_id = loc_match.village_id if not loc_match.uncertain else "UNKNOWN"
    village_name = loc_match.village if not loc_match.uncertain else "Unknown"

    missing_info: List[str] = []
    if village_id == "UNKNOWN":
        missing_info.append("location")

    # Risks & weather/road concerns explicitly mentioned
    risks: List[str] = []
    if any(k in lower for k in ("तबीयत", "चिकित्सा", "patient", "medical", "unconscious", "behos", "injured", "health", "deteriorating")):
        risks.append("Medical attention / deteriorating patient health")
    if any(k in lower for k in ("बुजुर्ग", "elderly", "grandfather", "dada")):
        risks.append("Vulnerable elderly patient")
    if any(k in lower for k in ("hypothermia", "frostbite", "सुन्न", "cold", "freezing")):
        risks.append("Cold exposure / hypothermia risk")
    if any(k in lower for k in ("avalanche", "हिमस्खलन", "buried", "trapped", "फंस", "फंसे")):
        risks.append("Entrapment / avalanche hazard")

    road_weather: List[str] = []
    if any(k in lower for k in ("snow", "snowfall", "बर्फ", "बर्फबारी", "baraf")):
        road_weather.append("Snow / heavy snowfall reported")
    if any(k in lower for k in ("road block", "blocked", "रास्ता बंद", "band", "jam")):
        road_weather.append("Road blockage reported")
    if any(k in lower for k in ("power", "बिजली", "bijli")):
        road_weather.append("Power outage reported")

    # Classify emergency_type conservatively from explicit cues
    if any(k in lower for k in ("avalanche", "हिमस्खलन", "baraf ka pahad", "buried")):
        etype = EmergencyType.AVALANCHE
    elif any(k in lower for k in ("hypothermia", "frostbite", "frostnip", "सुन्न", "behos", "unconscious")):
        etype = EmergencyType.HYPOTHERMIA_FROSTBITE
    elif any(k in lower for k in ("patient", "medical", "चिकित्सा", "तबीयत", "injured", "unwell", "deteriorating")):
        etype = EmergencyType.HYPOTHERMIA_FROSTBITE
    elif any(k in lower for k in ("shelter", "आश्रय", "rations", "fuel")):
        etype = EmergencyType.SHELTER_SUPPLY_SHORTAGE
    elif any(k in lower for k in ("power", "बिजली", "bijli", "generator")):
        etype = EmergencyType.POWER_OUTAGE
    elif any(k in lower for k in ("road block", "blocked", "रास्ता बंद", "snowfall")) and not any(
        k in lower for k in ("stranded", "फंस", "phas", "trapped")
    ):
        etype = EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK
    else:
        etype = EmergencyType.STRANDED_TRAVELLERS

    # Classify severity conservatively
    if any(k in lower for k in ("urgent", "urgently", "तुरंत", "sos", "unconscious", "behos", "critical", "buried", "deteriorating", "तबीयत खराब")):
        severity = Severity.CRITICAL
    elif any(k in lower for k in ("heavy", "freezing", "stranded", "trapped", "फंस", "phas", "patient", "medical", "चिकित्सा", "road block", "blocked")):
        severity = Severity.HIGH
    else:
        severity = Severity.MEDIUM

    people_affected = _extract_people_count(lower)
    if people_affected is None:
        missing_info.append("people_affected")

    rec_kind = _infer_resource_kind(etype, combined, severity)
    if etype == EmergencyType.HYPOTHERMIA_FROSTBITE and ("medical" in lower or "चिकित्सा" in lower):
        rec_kind = ResourceKind.AMBULANCE

    # Extract requested assistance conservatively without inventing details
    assistance_hits: List[str] = []
    if any(k in lower for k in ("helicopter", "हेलीकॉप्टर", "chopper")):
        assistance_hits.append("Helicopter evacuation")
    if any(k in lower for k in ("ambulance", "एंबुलेंस")):
        assistance_hits.append("Ambulance")
    if any(k in lower for k in ("medical", "चिकित्सा", "doctor", "patient", "तबीयत", "treatment", "first aid")):
        assistance_hits.append("Medical assistance")
    if any(k in lower for k in ("snow-clearing", "snow clearing", "jcb", "स्नो टीम", "clear")):
        assistance_hits.append("Snow-clearing team")
    if any(k in lower for k in ("generator", "जनरेटर", "bijli", "power")):
        assistance_hits.append("Mobile generator")
    if any(k in lower for k in ("shelter", "आश्रय", "rations", "fuel", "khana")):
        assistance_hits.append("Shelter supplies")
    if not assistance_hits and any(k in lower for k in ("rescue", "help", "madad", "मदद", "bachao")):
        assistance_hits.append("Emergency rescue assistance")
    requested_assistance = ", ".join(assistance_hits) if assistance_hits else "Unknown"

    return VoiceExtractionResult(
        village_id=village_id,
        village=village_name,
        emergency_type=etype.value,
        severity=severity.value,
        people_affected=people_affected,
        medical_or_environmental_risks=risks,
        injuries_or_immediate_risks=list(risks),
        road_or_weather_concerns=road_weather,
        requested_assistance=requested_assistance,
        missing_info=missing_info,
        recommended_resource_kind=rec_kind.value,
        protocol_topic=_infer_protocol_topic(etype),
    )


def _compute_priority_rank(store: StoreType, incident_id: str) -> int:
    incidents = store.scan("Incidents")
    ordered = sorted(
        incidents,
        key=lambda i: (SEVERITY_RANK.get(str(i.get("severity")), 9), str(i.get("id"))),
    )
    for idx, item in enumerate(ordered, start=1):
        if item.get("id") == incident_id:
            return idx
    return len(ordered) + 1


def process_voice_intake(
    req: VoiceIntakeRequest,
    store: StoreType,
    *,
    provider: Optional[VigilanceModelProvider] = None,
) -> Dict[str, Any]:
    """Process a live voice transcript through Vigilance's existing intake, triage, and Cedar pipeline."""
    stages: List[Dict[str, str]] = [
        {"step": 1, "label": "Voice captured", "status": "completed"},
        {"step": 2, "label": "Speech converted to text", "status": "completed"},
    ]

    # Optional Gemini API / local Ollama interpretation step (falls back transparently if unavailable)
    llm_result = interpret_transcript_with_llm(
        req.original_transcript,
        selected_language=req.selected_language,
        village_hint=req.village_hint,
        provider=req.interpreter_provider,
        model=req.interpreter_model,
    )
    llm_interp = llm_result.interpretation if llm_result.success else None

    # Step 3: Language detection
    if llm_interp is not None:
        detected_lang = (
            req.selected_language
            if req.selected_language in SUPPORTED_LANGUAGES
            else llm_interp.detected_language
        )
        detection = LanguageDetectionResult(
            detected_language=detected_lang,
            confidence=llm_interp.language_confidence,
            uncertain=llm_interp.language_uncertain,
            reason=f"Interpreted by {llm_result.provider_used} ({llm_result.model_used}).",
            provider=f"{llm_result.provider_used}:{llm_result.model_used}",
        )
    else:
        detection = detect_language(req.original_transcript, req.selected_language)
    stages.append(
        {
            "step": 3,
            "label": "Language detected",
            "status": "escalated" if detection.uncertain else "completed",
        }
    )

    # Step 4: English translation (preserving original transcript separately)
    if req.english_translation and req.english_translation.strip():
        translation = TranslationResult(
            original_text=req.original_transcript,
            english_translation=req.english_translation.strip(),
            source_language=detection.detected_language,
            status="translated" if detection.detected_language != "en" else "not_needed",
            provider="caller_supplied_translation",
        )
    elif llm_interp is not None and (llm_interp.english_translation or detection.detected_language == "en"):
        eng_text = llm_interp.english_translation or req.original_transcript.strip()
        translation = TranslationResult(
            original_text=req.original_transcript,
            english_translation=eng_text,
            source_language=detection.detected_language,
            status="not_needed" if detection.detected_language == "en" else "translated",
            provider=f"{llm_result.provider_used}:{llm_result.model_used}",
            note=f"Translated and interpreted by {llm_result.provider_used} ({llm_result.model_used}).",
        )
    else:
        translation = translate_to_english(
            req.original_transcript,
            detection.detected_language,
        )

    stages.append(
        {
            "step": 4,
            "label": "English translation generated",
            "status": (
                "completed"
                if translation.status in ("translated", "not_needed", "partial")
                else "failed"
            ),
        }
    )

    # Step 5-6: Extract details conservatively & classify severity
    if llm_interp is not None:
        extraction = VoiceExtractionResult(
            village_id=llm_interp.village_id,
            village=llm_interp.village,
            emergency_type=llm_interp.emergency_type,
            severity=llm_interp.severity,
            people_affected=llm_interp.people_affected,
            medical_or_environmental_risks=llm_interp.medical_or_environmental_risks,
            injuries_or_immediate_risks=(
                llm_interp.injuries_or_immediate_risks
                or llm_interp.medical_or_environmental_risks
            ),
            road_or_weather_concerns=llm_interp.road_or_weather_concerns,
            requested_assistance=llm_interp.requested_assistance,
            missing_info=llm_interp.missing_info,
            recommended_resource_kind=llm_interp.recommended_resource_kind,
            protocol_topic=llm_interp.protocol_topic,
        )
    else:
        extraction = extract_voice_signals(
            req.original_transcript,
            translation.english_translation,
            village_hint=req.village_hint,
        )
    stages.append({"step": 5, "label": "Incident details extracted", "status": "completed"})
    stages.append({"step": 6, "label": "Severity classified", "status": "completed"})

    # Resolve model provider (never activates live Bedrock automatically)
    requested_mode = req.mode or ModelMode.MOCK
    if requested_mode == ModelMode.LIVE:
        try:
            active_provider = provider or VigilanceModelProvider(mode=ModelMode.LIVE)
            # Trigger guard check cleanly if live mode was requested
            active_provider.complete("parse_message", {"message_id": "CHECK"})
        except LiveBedrockDisabledError:
            raise
    else:
        # Dynamic voice transcripts are not in static replay_cache.json; use mock deterministic provider
        active_provider = provider or VigilanceModelProvider(mode=ModelMode.MOCK)

    msg_id = f"VOICE-{uuid.uuid4().hex[:8].upper()}"
    incident_id = f"INC-{msg_id}"
    protocol = get_protocol(extraction.protocol_topic, store=store)
    protocol_label = protocol.get("title") or extraction.protocol_topic
    decision_basis = f"Decision based on: {protocol_label}"

    dispatch_outcome: Optional[Dict[str, Any]] = None
    cedar_decision_summary: Dict[str, Any]
    route_constraints: List[str] = []

    if extraction.village_id != "UNKNOWN":
        # Known village: run directly through VigilanceToolkit.parse_message_record + run_dispatch_with_replanning
        intake_kit = VigilanceToolkit(
            store=store,
            provider=active_provider,
            acting_role=ActingRole.INTAKE_AGENT,
            actor_id=f"voice-intake-{req.session_id}",
        )
        hints = {
            "expected_emergency_type": extraction.emergency_type,
            "expected_severity": extraction.severity,
            "people_affected_hint": extraction.people_affected if extraction.people_affected is not None else 1,
        }
        parse_res = intake_kit.parse_message_record(
            message_id=msg_id,
            text=req.original_transcript,
            language=detection.detected_language,
            village_id=extraction.village_id,
            village=extraction.village,
            metadata_hints=hints,
        )
        incident_id = parse_res["incident"]["id"]
        if parse_res["status"] == "parsed":
            dispatch_outcome = run_dispatch_with_replanning(
                incident_id,
                store,
                active_provider,
                max_attempts=3,
                acting_role=ActingRole.DISPATCH_AGENT,
            )
    else:
        # Missing or ambiguous location: do NOT invent a village. Persist incident with Unknown location,
        # evaluate Cedar ShareLocation guardrail, and escalate to human review.
        loc_check = resolve_canonical_location(
            f"{req.original_transcript} {translation.english_translation or ''}".strip(),
            village_hint=req.village_hint,
        )
        review_reason = (
            f"{loc_check.reason} Human dispatcher verification required before dispatching resources."
            if loc_check.uncertain
            else (
                "Caller did not specify a recognized district village (missing_info: location). "
                "Human dispatcher verification required before dispatching resources."
            )
        )
        record: Dict[str, Any] = {
            "id": incident_id,
            "source_message_id": msg_id,
            "emergency_type": extraction.emergency_type,
            "village_id": "UNKNOWN",
            "village": "Unknown",
            "people_affected": extraction.people_affected if extraction.people_affected is not None else 0,
            "people_affected_unknown": extraction.people_affected is None,
            "severity": extraction.severity,
            "location_consent": req.location_consent,
            "needs_helicopter": False,
            "recommended_resource_kind": extraction.recommended_resource_kind,
            "protocol_topic": extraction.protocol_topic,
            "decision_basis": decision_basis,
            "summary": f"{extraction.severity} {extraction.emergency_type.replace('_', ' ')} (location unknown)",
            "source_message": req.original_transcript,
            "language": detection.detected_language,
            "status": "human_review",
            "needs_human_review": True,
            "review_reason": review_reason,
            "created_at": _now_iso(),
            "is_simulation": True,
        }
        store.put_item("Incidents", record)
        share_decision = evaluate_and_execute_guard(
            ActionProposal(
                acting_role=ActingRole.INTAKE_AGENT,
                actor_id=f"voice-intake-{req.session_id}",
                action=GuardAction.SHARE_LOCATION,
                incident_id=incident_id,
                resource_id=incident_id,
                location_consent=req.location_consent,
            ),
            store,
        )
        _write_human_review_audit(
            store,
            agent=f"IntakeAgent:voice-intake-{req.session_id}",
            incident_id=incident_id,
            reason=record["review_reason"],
        )
        dispatch_outcome = {
            "status": "human_review",
            "attempts": 0,
            "decision": share_decision.model_dump(),
            "decision_basis": decision_basis,
            "blocked_attempts": [],
            "reason": record["review_reason"],
        }

    # Enrich stored incident with voice metadata while keeping original source_message untouched
    voice_updates: Dict[str, Any] = {
        "english_translation": translation.english_translation,
        "translation_status": translation.status,
        "translation_note": translation.note,
        "language_confidence": detection.confidence,
        "language_uncertain": detection.uncertain,
        "whisper_language": req.whisper_language,
        "whisper_confidence": req.whisper_confidence,
        "caller_verified": req.caller_verified,
        "verification_status": (
            "verified_by_caller" if req.caller_verified else "awaiting_caller_confirmation"
        ),
        "intake_channel": req.channel,
        "capture_method": req.capture_method,
        "session_id": req.session_id,
        "call_started_at": req.call_started_at or _now_iso(),
        "call_duration_sec": req.call_duration_sec,
        "medical_or_environmental_risks": extraction.medical_or_environmental_risks,
        "injuries_or_immediate_risks": extraction.injuries_or_immediate_risks,
        "road_or_weather_concerns": extraction.road_or_weather_concerns,
        "requested_assistance": extraction.requested_assistance,
        "missing_info": extraction.missing_info,
        "llm_provider": llm_result.provider_used,
        "llm_model": llm_result.model_used,
        "llm_fallback_used": llm_result.fallback_used,
        "llm_note": llm_result.error_note or (llm_interp.interpretation_notes if llm_interp else None),
    }
    if llm_interp is not None and llm_interp.summary:
        voice_updates["summary"] = llm_interp.summary
        voice_updates["llm_summary"] = llm_interp.summary
    if req.caller_ref_masked:
        voice_updates["caller_ref_masked"] = req.caller_ref_masked

    priority_rank = _compute_priority_rank(store, incident_id)
    voice_updates["priority_rank"] = priority_rank
    stored_incident = store.update_item("Incidents", incident_id, updates=voice_updates)

    # Gather route constraints for known village
    if extraction.village_id != "UNKNOWN":
        roads = store.scan("Roads")
        for rd in roads:
            if rd.get("from") == extraction.village_id or rd.get("to") == extraction.village_id:
                if rd.get("status") == "blocked":
                    route_constraints.append(
                        f"{rd['id']} ({rd['from_village']} ↔ {rd['to_village']}) blocked ({rd.get('block_reason')}, alt={rd.get('alt_mode', 'none')})"
                    )

    # Determine recommended resource availability
    all_resources = store.scan("Resources")
    matching_resources = [
        r for r in all_resources if r.get("kind") == extraction.recommended_resource_kind
    ]
    available_matching = [r for r in matching_resources if r.get("status") == "available"]
    recommended_resource_info = {
        "kind": extraction.recommended_resource_kind,
        "available_count": len(available_matching),
        "total_count": len(matching_resources),
        "candidate_id": (
            stored_incident.get("assigned_resource")
            or (available_matching[0]["id"] if available_matching else None)
        ),
        "availability_status": (
            "assigned_pending_or_active"
            if stored_incident.get("assigned_resource")
            else ("available" if available_matching else "unavailable")
        ),
    }

    decision_payload = (dispatch_outcome or {}).get("decision") or {}
    if stored_incident.get("status") == "assigned":
        cedar_status = "ALLOW"
        supervisor_status = "not_required"
    elif stored_incident.get("status") == "pending_approval":
        cedar_status = "PENDING_SUPERVISOR_APPROVAL"
        supervisor_status = "pending_approval"
    else:
        cedar_status = (
            "ALLOW"
            if decision_payload.get("allowed")
            else ("DENY" if decision_payload else "ESCALATED")
        )
        supervisor_status = "human_review_required"

    cedar_decision_summary = {
        "status": cedar_status,
        "policy_id": decision_payload.get("policy_id"),
        "reason": decision_payload.get("reason") or stored_incident.get("review_reason"),
        "audit_id": decision_payload.get("audit_id"),
    }

    stages.extend(
        [
            {"step": 7, "label": "Priority assigned", "status": "completed"},
            {"step": 8, "label": "Resource recommendation generated", "status": "completed"},
            {
                "step": 9,
                "label": "Cedar authorization checked",
                "status": "completed" if cedar_status == "ALLOW" else "escalated",
            },
            {
                "step": 10,
                "label": "Supervisor approval requested if necessary",
                "status": (
                    "escalated"
                    if supervisor_status in ("pending_approval", "human_review_required")
                    else "completed"
                ),
            },
        ]
    )

    return {
        "is_simulation": True,
        "model_mode": active_provider.mode.value,
        "interpreter": {
            "requested_provider": llm_result.provider_requested,
            "provider_used": llm_result.provider_used,
            "model_used": llm_result.model_used,
            "fallback_used": llm_result.fallback_used,
            "note": llm_result.error_note or (llm_interp.interpretation_notes if llm_interp else None),
            "summary": llm_interp.summary if llm_interp else stored_incident.get("summary"),
        },
        "incident_id": incident_id,
        "incident": stored_incident,
        "language_detection": detection.model_dump(),
        "translation": translation.model_dump(),
        "extraction": extraction.model_dump(),
        "priority_rank": priority_rank,
        "recommended_resource": recommended_resource_info,
        "route_constraints": route_constraints,
        "cedar_decision": cedar_decision_summary,
        "supervisor_approval_status": supervisor_status,
        "protocol": protocol,
        "pipeline_stages": stages,
        "dispatch_outcome": dispatch_outcome,
    }


def translate_and_extract_transcript(req: TranslateRequest) -> Dict[str, Any]:
    """Translate transcript to English via Ollama (primary) and extract structured fields.

    Falls back transparently to the local deterministic lexicon only when Ollama
    (and Gemini if configured) are unreachable or fail. Performs NO dispatch or writes.
    """
    llm_result = interpret_transcript_with_llm(
        req.text,
        selected_language=req.selected_language,
        village_hint=req.village_hint,
        provider=req.provider,
        model=req.model,
    )
    llm_interp = llm_result.interpretation if llm_result.success else None

    if llm_interp is not None:
        detected_lang = (
            req.selected_language
            if req.selected_language in SUPPORTED_LANGUAGES
            else llm_interp.detected_language
        )
        detection = LanguageDetectionResult(
            detected_language=detected_lang,
            confidence=llm_interp.language_confidence,
            uncertain=llm_interp.language_uncertain,
            reason=f"Interpreted by {llm_result.provider_used} ({llm_result.model_used}).",
            provider=f"{llm_result.provider_used}:{llm_result.model_used}",
        )
        eng_text = llm_interp.english_translation or req.text.strip()
        translation = TranslationResult(
            original_text=req.text,
            english_translation=eng_text,
            source_language=detected_lang,
            status="not_needed" if detected_lang == "en" else "translated",
            provider=f"{llm_result.provider_used}:{llm_result.model_used}",
            note=(
                llm_interp.interpretation_notes
                or f"Translated and extracted by {llm_result.provider_used} ({llm_result.model_used})."
            ),
        )
        extraction = VoiceExtractionResult(
            village_id=llm_interp.village_id,
            village=llm_interp.village,
            emergency_type=llm_interp.emergency_type,
            severity=llm_interp.severity,
            people_affected=llm_interp.people_affected,
            medical_or_environmental_risks=llm_interp.medical_or_environmental_risks,
            injuries_or_immediate_risks=(
                llm_interp.injuries_or_immediate_risks
                or llm_interp.medical_or_environmental_risks
            ),
            road_or_weather_concerns=llm_interp.road_or_weather_concerns,
            requested_assistance=llm_interp.requested_assistance,
            missing_info=llm_interp.missing_info,
            recommended_resource_kind=llm_interp.recommended_resource_kind,
            protocol_topic=llm_interp.protocol_topic,
        )
        summary = llm_interp.summary
    else:
        detection = detect_language(req.text, req.selected_language)
        source_lang = (
            detection.detected_language
            if detection.detected_language != "uncertain"
            else "uncertain"
        )
        translation = translate_to_english(req.text, source_lang)
        if llm_result.fallback_used and llm_result.error_note:
            translation = translation.model_copy(
                update={
                    "note": f"{llm_result.error_note} {translation.note or ''}".strip()
                }
            )
        extraction = extract_voice_signals(
            req.text,
            translation.english_translation,
            village_hint=req.village_hint,
        )
        summary = None

    return {
        "is_simulation": True,
        "language_detection": detection.model_dump(),
        "translation": translation.model_dump(),
        "extraction": extraction.model_dump(),
        "interpreter": {
            "requested_provider": llm_result.provider_requested,
            "provider_used": llm_result.provider_used,
            "model_used": llm_result.model_used,
            "fallback_used": llm_result.fallback_used,
            "note": llm_result.error_note or (llm_interp.interpretation_notes if llm_interp else None),
            "summary": summary,
        },
    }


def verify_voice_incident(req: VoiceVerifyRequest, store: StoreType) -> Dict[str, Any]:
    """Record caller confirmation of extracted location & critical details on an incident."""
    incident = store.get_item("Incidents", req.incident_id)
    if incident is None:
        raise KeyError(f"Incident '{req.incident_id}' not found.")

    updates: Dict[str, Any] = {
        "caller_verified": True,
        "verification_status": "verified_by_caller",
        "verified_at": _now_iso(),
    }
    if req.location_consent is not None:
        updates["location_consent"] = req.location_consent
    if req.confirmed_people_affected is not None:
        updates["people_affected"] = req.confirmed_people_affected
        updates["people_affected_unknown"] = False

    if req.confirmed_village:
        hint_lower = req.confirmed_village.strip().lower()
        matched = next(
            (
                v
                for v in build_villages()
                if v.name.lower() == hint_lower or v.id.lower() == hint_lower
            ),
            None,
        )
        if matched is not None:
            updates["village_id"] = matched.id
            updates["village"] = matched.name
            existing_missing = [
                m for m in (incident.get("missing_info") or []) if m != "location"
            ]
            updates["missing_info"] = existing_missing

    if req.notes:
        updates["caller_verification_notes"] = req.notes

    updated = store.update_item("Incidents", req.incident_id, updates=updates)
    audit_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
    store.put_item(
        "AuditLog",
        {
            "id": audit_id,
            "time": _now_iso(),
            "agent": "CallerVerification",
            "action": "CALLER_DETAILS_CONFIRMED",
            "cedar_result": "N/A",
            "policy_id": None,
            "deciding_policies": [],
            "incident_id": req.incident_id,
            "resource_id": str(updated.get("assigned_resource") or "UNASSIGNED"),
            "reason": (
                f"Caller confirmed extracted details (village={updated.get('village')}, "
                f"severity={updated.get('severity')}, people={updated.get('people_affected')})."
            ),
            "is_simulation": True,
        },
    )
    return {
        "is_simulation": True,
        "verified": True,
        "audit_id": audit_id,
        "incident": updated,
    }
