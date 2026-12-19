"""Canonical district location loader, STT variation matcher, and protected-name guard.

Loads all canonical villages, shelters, roads, and district landmarks directly from
Vigilance's existing district data (`data/district_graph.json` and `data/shelters.json`,
falling back to `backend.generate_data` builders). Never hardcodes a separate list.
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from backend.generate_data import (
    DEFAULT_DATA_DIR,
    build_roads,
    build_shelters,
    build_villages,
)

# General Unicode Devanagari -> approximate Latin phonetic transliteration tables
_DEVA_CONSONANTS: Dict[str, str] = {
    "क": "k",
    "ख": "kh",
    "ग": "g",
    "घ": "gh",
    "ङ": "ng",
    "च": "ch",
    "छ": "chh",
    "ज": "j",
    "झ": "jh",
    "ञ": "ny",
    "ट": "t",
    "ठ": "th",
    "ड": "d",
    "ढ": "dh",
    "ण": "n",
    "त": "t",
    "थ": "th",
    "द": "d",
    "ध": "dh",
    "न": "n",
    "प": "p",
    "फ": "ph",
    "ब": "b",
    "भ": "bh",
    "म": "m",
    "य": "y",
    "र": "r",
    "ल": "l",
    "व": "v",
    "श": "sh",
    "ष": "sh",
    "स": "s",
    "ह": "h",
    "क़": "q",
    "ख़": "kh",
    "ग़": "gh",
    "ज़": "z",
    "ड़": "d",
    "ढ़": "dh",
    "फ़": "f",
}

_DEVA_INDEPENDENT_VOWELS: Dict[str, str] = {
    "अ": "a",
    "आ": "aa",
    "इ": "i",
    "ई": "ee",
    "उ": "u",
    "ऊ": "oo",
    "ऋ": "ri",
    "ए": "e",
    "ऐ": "ai",
    "ओ": "o",
    "औ": "au",
}

_DEVA_MATRAS: Dict[str, str] = {
    "ा": "a",
    "ि": "i",
    "ी": "ee",
    "ु": "u",
    "ू": "oo",
    "ृ": "ri",
    "े": "e",
    "ै": "ai",
    "ो": "o",
    "ौ": "au",
    "ॉ": "o",
    "ॅ": "e",
}

_STOPWORDS = {
    "we",
    "are",
    "in",
    "at",
    "on",
    "to",
    "from",
    "the",
    "a",
    "an",
    "and",
    "or",
    "is",
    "for",
    "need",
    "help",
    "urgent",
    "trapped",
    "stranded",
    "road",
    "block",
    "blocked",
    "hum",
    "ham",
    "mein",
    "me",
    "hai",
    "hain",
    "phas",
    "gaye",
    "aur",
    "ko",
    "ka",
    "ki",
    "ke",
    "se",
    "par",
    "hamen",
    "hamein",
    "turant",
    "madad",
    "chahiye",
    "gaon",
    "village",
    "medical",
    "assistance",
}

# Literal mistranslation artifacts that must never replace a matched canonical place name
_KNOWN_LITERAL_ARTIFACTS: Dict[str, Tuple[str, ...]] = {
    "Surya Top": (
        "sun tunnel",
        "sun top",
        "sun peak",
        "solar top",
        "sunny top",
        "sun summit",
    ),
    "Meghdoot Valley": (
        "cloud messenger valley",
        "cloud valley",
        "messenger valley",
    ),
    "Thandapani": (
        "cold water",
        "chilly water",
    ),
    "Shikhar Ridge": (
        "peak ridge",
        "summit ridge",
    ),
}


class CanonicalLocations(BaseModel):
    district_name: str
    villages: List[Dict[str, str]]
    shelters: List[Dict[str, str]]
    roads: List[Dict[str, str]]
    protected_names: List[str]


class LocationMatchResult(BaseModel):
    village_id: str = "UNKNOWN"
    village: str = "Unknown"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    uncertain: bool = False
    matched_span: Optional[str] = None
    candidate_suggestions: List[str] = Field(default_factory=list)
    reason: str = "No district location matched."


@lru_cache(maxsize=4)
def load_canonical_locations(data_dir: Optional[str] = None) -> CanonicalLocations:
    """Load canonical villages, shelters, roads, and district name from existing district data."""
    base_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    graph_path = base_dir / "district_graph.json"
    shelters_path = base_dir / "shelters.json"

    if graph_path.exists():
        graph_raw = json.loads(graph_path.read_text(encoding="utf-8"))
        district_raw = str(graph_raw.get("district_name") or "Rudragiri Hill District")
        villages_raw = graph_raw.get("villages") or []
        roads_raw = graph_raw.get("roads") or []
    else:
        v_objs = build_villages()
        r_objs = build_roads(v_objs)
        district_raw = "Rudragiri Hill District"
        villages_raw = [{"id": v.id, "name": v.name} for v in v_objs]
        roads_raw = [
            {"id": r.id, "from_village": r.from_village, "to_village": r.to_village}
            for r in r_objs
        ]

    if shelters_path.exists():
        shelters_raw = json.loads(shelters_path.read_text(encoding="utf-8"))
    else:
        v_objs = build_villages()
        shelters_raw = [
            {
                "id": s.id,
                "name": s.name,
                "village_id": s.village_id,
                "village": s.village,
            }
            for s in build_shelters(v_objs)
        ]

    district_clean = re.sub(r"\s*\(Simulation\)\s*$", "", district_raw, flags=re.IGNORECASE).strip()

    villages = [
        {"id": str(v["id"]), "name": str(v["name"])}
        for v in villages_raw
        if v.get("id") and v.get("name")
    ]
    shelters = [
        {
            "id": str(s["id"]),
            "name": str(s["name"]),
            "village_id": str(s["village_id"]),
            "village": str(s["village"]),
        }
        for s in shelters_raw
        if s.get("id") and s.get("name")
    ]
    roads = [
        {
            "id": str(r["id"]),
            "from_village": str(r.get("from_village") or ""),
            "to_village": str(r.get("to_village") or ""),
        }
        for r in roads_raw
        if r.get("id")
    ]

    seen: set[str] = set()
    protected: List[str] = []
    for name in (
        [district_clean]
        + [v["name"] for v in villages]
        + [s["name"] for s in shelters]
        + [r["id"] for r in roads]
    ):
        if name and name not in seen:
            seen.add(name)
            protected.append(name)

    return CanonicalLocations(
        district_name=district_clean,
        villages=villages,
        shelters=shelters,
        roads=roads,
        protected_names=protected,
    )


def transliterate_devanagari(text: str) -> str:
    """Convert Devanagari script to approximate Latin phonetics for location matching."""
    if not text:
        return ""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _DEVA_INDEPENDENT_VOWELS:
            out.append(_DEVA_INDEPENDENT_VOWELS[ch])
            i += 1
            continue
        if ch in _DEVA_CONSONANTS:
            base = _DEVA_CONSONANTS[ch]
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt == "\u093c":  # nukta
                nxt = text[i + 2] if i + 2 < n else ""
                i += 1
            if nxt == "\u094d":  # virama / halant suppresses inherent 'a'
                out.append(base)
                i += 2
                continue
            if nxt in _DEVA_MATRAS:
                out.append(base + _DEVA_MATRAS[nxt])
                i += 2
                continue
            # Inherent 'a' unless at end of word
            at_word_end = not nxt or not ("\u0900" <= nxt <= "\u097F")
            out.append(base if at_word_end else base + "a")
            i += 1
            continue
        if ch in ("\u0902", "\u0901"):  # anusvara / chandrabindu
            out.append("n")
            i += 1
            continue
        if ch in ("।", "॥"):
            out.append(".")
            i += 1
            continue
        if ch in _DEVA_MATRAS:
            out.append(_DEVA_MATRAS[ch])
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _phonetic_norm(value: str) -> str:
    s = transliterate_devanagari(value).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # Collapse common Indic-Latin vowel/consonant spelling variations
    s = s.replace("aa", "a").replace("ee", "i").replace("oo", "u")
    s = s.replace("ph", "f").replace("w", "v").replace("ey", "i")
    return s


def _ngram_spans(text: str, max_n: int = 3) -> List[Tuple[str, str]]:
    """Return `(raw_span, normalized_phonetic_span)` pairs for 1..max_n word windows."""
    tokens = re.findall(r"[\w\u0900-\u097F]+", text)
    spans: List[Tuple[str, str]] = []
    for size in range(1, max_n + 1):
        for start in range(0, len(tokens) - size + 1):
            raw_words = tokens[start : start + size]
            raw_span = " ".join(raw_words)
            norm = _phonetic_norm(raw_span)
            norm_words = norm.split()
            if not norm_words or all(w in _STOPWORDS for w in norm_words):
                continue
            spans.append((raw_span, norm))
    return spans


def resolve_canonical_location(
    text: str,
    *,
    village_hint: Optional[str] = None,
    canonical: Optional[CanonicalLocations] = None,
) -> LocationMatchResult:
    """Match a transcript (or STT variation) to a canonical village only when confident."""
    locs = canonical or load_canonical_locations()
    cleaned = text.strip()
    lower = cleaned.lower()

    # 1. Exact substring match against canonical village names / IDs
    for v in locs.villages:
        pattern = re.compile(rf"(?<!\w){re.escape(v['name'])}(?!\w)", re.IGNORECASE)
        m = pattern.search(cleaned)
        if m:
            return LocationMatchResult(
                village_id=v["id"],
                village=v["name"],
                confidence=1.0,
                uncertain=False,
                matched_span=m.group(0),
                reason=f"Exact canonical village match '{v['name']}'.",
            )
        id_pat = re.compile(rf"(?<!\w){re.escape(v['id'])}(?!\w)", re.IGNORECASE)
        m_id = id_pat.search(cleaned)
        if m_id:
            return LocationMatchResult(
                village_id=v["id"],
                village=v["name"],
                confidence=1.0,
                uncertain=False,
                matched_span=m_id.group(0),
                reason=f"Exact canonical village ID match '{v['id']}'.",
            )

    # 1b. Exact shelter name match -> maps to its canonical village
    for s in locs.shelters:
        s_pat = re.compile(rf"(?<!\w){re.escape(s['name'])}(?!\w)", re.IGNORECASE)
        m_s = s_pat.search(cleaned)
        if m_s:
            return LocationMatchResult(
                village_id=s["village_id"],
                village=s["village"],
                confidence=1.0,
                uncertain=False,
                matched_span=m_s.group(0),
                reason=f"Exact canonical shelter match '{s['name']}' ({s['village']}).",
            )

    # 2. Phonetic / Devanagari / STT-variation fuzzy matching across 1..3-word spans
    if cleaned:
        spans = _ngram_spans(cleaned, max_n=3)
        best_by_village: Dict[str, Tuple[float, str]] = {}
        for v in locs.villages:
            target_norm = _phonetic_norm(v["name"])
            target_words = len(target_norm.split())
            best_score = 0.0
            best_span = ""
            for raw_span, span_norm in spans:
                span_words = len(span_norm.split())
                # Avoid matching a 1-word common token against a 2-word village unless strongly similar
                if abs(span_words - target_words) > 1:
                    continue
                if len(span_norm) < 4:
                    continue
                score = SequenceMatcher(None, span_norm, target_norm).ratio()
                if span_norm == target_norm:
                    score = 1.0
                if score > best_score:
                    best_score = score
                    best_span = raw_span
            best_by_village[v["id"]] = (best_score, best_span)

        ranked = sorted(
            (
                (score, span, v)
                for v in locs.villages
                for score, span in [best_by_village[v["id"]]]
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        if ranked:
            top_score, top_span, top_v = ranked[0]
            second_score = ranked[1][0] if len(ranked) > 1 else 0.0
            margin = top_score - second_score

            # Confident STT / Devanagari variation match
            if top_score >= 0.80 and (margin >= 0.12 or top_score >= 0.95):
                return LocationMatchResult(
                    village_id=top_v["id"],
                    village=top_v["name"],
                    confidence=round(top_score, 2),
                    uncertain=False,
                    matched_span=top_span,
                    reason=(
                        f"Matched speech/Devanagari variation '{top_span}' to canonical village "
                        f"'{top_v['name']}' (similarity={top_score:.2f})."
                    ),
                )

            # Ambiguous / low-confidence variation -> flag for human review rather than guessing
            if top_score >= 0.65:
                suggestions = [v["name"] for sc, _, v in ranked[:2] if sc >= 0.65]
                return LocationMatchResult(
                    village_id="UNKNOWN",
                    village="Unknown",
                    confidence=round(top_score, 2),
                    uncertain=True,
                    matched_span=top_span,
                    candidate_suggestions=suggestions,
                    reason=(
                        f"Ambiguous location variation '{top_span}' near {suggestions} "
                        f"(similarity={top_score:.2f}); flagged for human verification."
                    ),
                )

    # 3. Caller-selected village hint (if supplied explicitly)
    if village_hint:
        hint_lower = village_hint.strip().lower()
        for v in locs.villages:
            if v["name"].lower() == hint_lower or v["id"].lower() == hint_lower:
                return LocationMatchResult(
                    village_id=v["id"],
                    village=v["name"],
                    confidence=0.95,
                    uncertain=False,
                    matched_span=None,
                    reason=f"Matched caller-supplied village hint '{v['name']}'.",
                )

    return LocationMatchResult(
        village_id="UNKNOWN",
        village="Unknown",
        confidence=0.0,
        uncertain=False,
        reason="No recognized district location found in transcript.",
    )


def enforce_protected_locations_in_translation(
    english_translation: Optional[str],
    *,
    location_match: Optional[LocationMatchResult] = None,
    canonical: Optional[CanonicalLocations] = None,
) -> Optional[str]:
    """Ensure protected Vigilance place names are never altered or literally translated."""
    if not english_translation:
        return english_translation

    locs = canonical or load_canonical_locations()
    result = english_translation

    # 1. Restore exact canonical spelling/capitalization for any protected name present
    for name in sorted(locs.protected_names, key=len, reverse=True):
        pat = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
        result = pat.sub(name, result)

    # 2. If a canonical village was confidently matched from Devanagari/STT variation,
    #    ensure the canonical English name appears intact (never left as Devanagari or literal gloss).
    if (
        location_match is not None
        and location_match.village != "Unknown"
        and not location_match.uncertain
    ):
        canonical_name = location_match.village
        canon_pat = re.compile(rf"(?<!\w){re.escape(canonical_name)}(?!\w)", re.IGNORECASE)

        if not canon_pat.search(result):
            if location_match.matched_span and location_match.matched_span in result:
                result = result.replace(location_match.matched_span, canonical_name)
            elif location_match.matched_span:
                span_pat = re.compile(
                    rf"(?<!\w){re.escape(location_match.matched_span)}(?!\w)",
                    re.IGNORECASE,
                )
                result = span_pat.sub(canonical_name, result)

        # Guard against known literal mistranslation artifacts (e.g. "sun tunnel" -> "Surya Top")
        if not canon_pat.search(result):
            for artifact in _KNOWN_LITERAL_ARTIFACTS.get(canonical_name, ()):
                art_pat = re.compile(rf"(?<!\w){re.escape(artifact)}(?!\w)", re.IGNORECASE)
                if art_pat.search(result):
                    result = art_pat.sub(canonical_name, result)
                    break

    return result
