"""Tests for local faster-whisper transcription, POST /transcribe, Ollama translation, and verification."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import handlers
from backend.db import InMemoryDynamoStore
from backend.local_server import app
from backend.seed import seed_store
from backend.whisper_service import (
    AudioDecodeError,
    EmptyAudioError,
    WhisperUnavailableError,
    decode_audio_bytes,
    transcribe_audio_bytes,
)

HINDI_TRANSCRIPT = "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।"
ENGLISH_TRANSCRIPT = "We are stranded in Surya Top because of heavy snowfall. One person needs medical assistance."
HINGLISH_TRANSCRIPT = (
    "Hum gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye."
)


class _FakeWhisperModel:
    def __init__(self, segments, info) -> None:
        self._segments = segments
        self._info = info
        self.calls = []

    def transcribe(self, audio_path: str, **kwargs):
        self.calls.append((audio_path, kwargs))
        return iter(self._segments), self._info


def _fresh_store() -> InMemoryDynamoStore:
    store = InMemoryDynamoStore()
    seed_store(store)
    return store


def test_whisper_transcribes_hindi_english_and_hinglish_preserving_verbatim_text():
    # 1. Hindi with manual language="hi"
    hi_model = _FakeWhisperModel(
        segments=[SimpleNamespace(text=f" {HINDI_TRANSCRIPT} ", avg_logprob=-0.18, no_speech_prob=0.02)],
        info=SimpleNamespace(language="hi", language_probability=0.97, duration=4.2),
    )
    hi_res = transcribe_audio_bytes(
        b"WEBM_FAKE_BYTES_HI",
        filename="call.webm",
        content_type="audio/webm;codecs=opus",
        selected_language="hi",
        model_override=hi_model,
    )
    assert hi_res.status == "transcribed"
    assert hi_res.transcript == HINDI_TRANSCRIPT
    assert hi_res.whisper_language == "hi"
    assert hi_res.confidence > 0.8
    assert hi_model.calls[0][1]["language"] == "hi"

    # 2. English with auto language detection
    en_model = _FakeWhisperModel(
        segments=[SimpleNamespace(text=ENGLISH_TRANSCRIPT, avg_logprob=-0.12, no_speech_prob=0.01)],
        info=SimpleNamespace(language="en", language_probability=0.99, duration=5.0),
    )
    en_res = transcribe_audio_bytes(
        b"WEBM_FAKE_BYTES_EN",
        filename="call.webm",
        content_type="audio/webm",
        selected_language="auto",
        model_override=en_model,
    )
    assert en_res.status == "transcribed"
    assert en_res.transcript == ENGLISH_TRANSCRIPT
    assert en_res.whisper_language == "en"
    assert en_model.calls[0][1]["language"] is None

    # 3. Hinglish with auto language detection
    hg_model = _FakeWhisperModel(
        segments=[SimpleNamespace(text=HINGLISH_TRANSCRIPT, avg_logprob=-0.28, no_speech_prob=0.05)],
        info=SimpleNamespace(language="en", language_probability=0.78, duration=4.8),
    )
    hg_res = transcribe_audio_bytes(
        b"OGG_FAKE_BYTES_HG",
        filename="call.ogg",
        content_type="audio/ogg;codecs=opus",
        selected_language="hinglish",
        model_override=hg_model,
    )
    assert hg_res.status == "transcribed"
    assert hg_res.transcript == HINGLISH_TRANSCRIPT
    assert hg_model.calls[0][1]["language"] is None


def test_whisper_handles_silence_empty_audio_decode_error_and_unavailable():
    # Empty bytes
    with pytest.raises(EmptyAudioError, match="empty"):
        transcribe_audio_bytes(b"")

    # Silence / no speech segments
    silent_model = _FakeWhisperModel(
        segments=[],
        info=SimpleNamespace(language="en", language_probability=0.1, duration=2.0),
    )
    silent_res = transcribe_audio_bytes(b"WEBM_SILENCE", model_override=silent_model)
    assert silent_res.status == "no_speech"
    assert silent_res.transcript == ""
    assert silent_res.confidence == 0.0

    # Corrupt audio decode failure
    class _CorruptModel:
        def transcribe(self, *_args, **_kwargs):
            raise ValueError("Invalid data found when processing input")

    with pytest.raises(AudioDecodeError, match="Could not decode"):
        transcribe_audio_bytes(b"CORRUPT_AUDIO", model_override=_CorruptModel())

    # Unavailable model failure
    class _BrokenLoaderModel:
        def transcribe(self, *_args, **_kwargs):
            raise RuntimeError("Model weights missing offline")

    with pytest.raises(WhisperUnavailableError, match="Whisper transcription failed"):
        transcribe_audio_bytes(b"WEBM_OK", model_override=_BrokenLoaderModel())


def test_http_post_transcribe_endpoint_formats_and_errors():
    handlers._DEFAULT_LOCAL_STORE = _fresh_store()
    client = TestClient(app)

    # 1. Empty audio upload -> 400
    empty_resp = client.post(
        "/transcribe",
        files={"file": ("empty.webm", b"", "audio/webm")},
        data={"selected_language": "auto"},
    )
    assert empty_resp.status_code == 400
    assert "Empty" in empty_resp.json()["error"]

    # 2. Hinglish WebM/Opus upload -> 200 with Hinglish language detection
    hg_model = _FakeWhisperModel(
        segments=[SimpleNamespace(text=HINGLISH_TRANSCRIPT, avg_logprob=-0.2, no_speech_prob=0.03)],
        info=SimpleNamespace(language="en", language_probability=0.81, duration=3.6),
    )
    with patch("backend.whisper_service.get_whisper_model", return_value=hg_model):
        ok_resp = client.post(
            "/transcribe",
            files={"file": ("recording.webm", b"WEBM_OPUS_BYTES", "audio/webm;codecs=opus")},
            data={"selected_language": "auto"},
        )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["status"] == "transcribed"
    assert body["transcript"] == HINGLISH_TRANSCRIPT
    assert body["detected_language"] == "hinglish"
    assert body["provider"] == "faster-whisper"

    # 3. Failed transcription -> 503
    with patch(
        "backend.whisper_service.get_whisper_model",
        side_effect=WhisperUnavailableError("faster-whisper model missing"),
    ):
        fail_resp = client.post(
            "/transcribe",
            files={"file": ("recording.webm", b"WEBM_BYTES", "audio/webm")},
            data={"selected_language": "hi"},
        )
    assert fail_resp.status_code == 503
    assert "Whisper" in fail_resp.json()["error"]


def test_post_translate_uses_ollama_as_primary_and_handles_missing_location():
    client = TestClient(app)

    ollama_payload = json.dumps(
        {
            "detected_language": "hi",
            "language_confidence": 0.96,
            "language_uncertain": False,
            "english_translation": "We are trapped in snow; an elderly person is falling ill here.",
            "village_id": "UNKNOWN",
            "village": "Unknown",
            "emergency_type": "hypothermia_frostbite",
            "severity": "CRITICAL",
            "people_affected": 1,
            "injuries_or_immediate_risks": ["Elderly person falling ill", "Cold exposure"],
            "road_or_weather_concerns": ["Trapped in snow"],
            "requested_assistance": "Medical assistance",
            "missing_info": ["location"],
            "recommended_resource_kind": "ambulance",
            "protocol_topic": "hypothermia_triage",
            "summary": "Critical elderly patient trapped in snow (location unknown).",
        }
    )

    mock_get = MagicMock()
    mock_get.return_value.status_code = 200
    mock_get.return_value.raise_for_status.return_value = None
    mock_get.return_value.json.return_value = {"models": [{"name": "llama3.2:1b"}]}

    mock_post = MagicMock()
    mock_post.return_value.status_code = 200
    mock_post.return_value.raise_for_status.return_value = None
    mock_post.return_value.json.return_value = {"message": {"content": ollama_payload}}

    with (
        patch("backend.voice_interpreter.httpx.get", mock_get),
        patch("backend.voice_interpreter.httpx.post", mock_post),
    ):
        resp = client.post(
            "/translate",
            json={"text": HINDI_TRANSCRIPT, "selected_language": "auto"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["interpreter"]["provider_used"] == "ollama"
    assert data["interpreter"]["fallback_used"] is False
    assert data["translation"]["original_text"] == HINDI_TRANSCRIPT
    assert (
        data["translation"]["english_translation"]
        == "We are trapped in snow; an elderly person is falling ill here."
    )
    assert data["extraction"]["village"] == "Unknown"
    assert data["extraction"]["village_id"] == "UNKNOWN"
    assert "location" in data["extraction"]["missing_info"]
    assert data["extraction"]["requested_assistance"] == "Medical assistance"


def test_voice_intake_verify_endpoint_updates_caller_verification():
    handlers._DEFAULT_LOCAL_STORE = _fresh_store()
    client = TestClient(app)

    vi_resp = client.post(
        "/voice-intake",
        json={
            "session_id": "CALL-VER-1",
            "capture_method": "microphone_whisper",
            "original_transcript": HINDI_TRANSCRIPT,
            "selected_language": "hi",
            "caller_verified": False,
        },
    )
    assert vi_resp.status_code == 200
    inc_id = vi_resp.json()["incident_id"]
    assert vi_resp.json()["incident"]["caller_verified"] is False

    ver_resp = client.post(
        "/voice-intake/verify",
        json={
            "incident_id": inc_id,
            "confirmed_village": "Surya Top",
            "confirmed_people_affected": 2,
            "location_consent": True,
        },
    )
    assert ver_resp.status_code == 200
    ver_body = ver_resp.json()
    assert ver_body["verified"] is True
    assert ver_body["incident"]["caller_verified"] is True
    assert ver_body["incident"]["village"] == "Surya Top"
    assert ver_body["incident"]["village_id"] == "V08"
    assert ver_body["incident"]["people_affected"] == 2


def _make_test_webm_opus_bytes(
    duration_sec: float = 0.6, sample_rate: int = 48000, freq_hz: float = 440.0
) -> bytes:
    """Encode a real WebM/Opus recording in-process using PyAV (same container as Chrome MediaRecorder)."""
    t = np.linspace(0.0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    samples = (np.sin(2.0 * np.pi * freq_hz * t) * 0.25).astype(np.float32)

    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        with av.open(str(tmp_path), mode="w", format="webm") as out_container:
            stream = out_container.add_stream("libopus", rate=sample_rate, layout="mono")
            resampler = av.AudioResampler(
                format=stream.codec_context.format.name,
                layout="mono",
                rate=sample_rate,
            )
            chunk = 960
            for start in range(0, len(samples), chunk):
                pcm = samples[start : start + chunk]
                frame = av.AudioFrame.from_ndarray(pcm[np.newaxis, :], format="flt", layout="mono")
                frame.sample_rate = sample_rate
                frame.pts = start
                for rframe in resampler.resample(frame):
                    for pkt in stream.encode(rframe):
                        out_container.mux(pkt)
            for rframe in resampler.resample(None):
                for pkt in stream.encode(rframe):
                    out_container.mux(pkt)
            for pkt in stream.encode(None):
                out_container.mux(pkt)
        return tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_decode_audio_bytes_decodes_real_webm_opus_without_metadata_errors():
    webm_bytes = _make_test_webm_opus_bytes(duration_sec=0.6)
    waveform, duration_sec = decode_audio_bytes(
        webm_bytes,
        filename="recording.webm",
        content_type="audio/webm;codecs=opus",
        sampling_rate=16000,
    )
    assert isinstance(waveform, np.ndarray)
    assert waveform.dtype == np.float32
    assert waveform.ndim == 1
    assert len(waveform) > 8000
    assert 0.5 <= duration_sec <= 0.8

    # Corrupt WebM bytes should raise AudioDecodeError rather than TypeError / 503
    with pytest.raises(AudioDecodeError, match="decode"):
        decode_audio_bytes(b"NOT_A_WEBM_FILE", filename="bad.webm", content_type="audio/webm")


def test_regression_faster_whisper_pyav19_metadata_errors_avoided_end_to_end():
    """Regression: faster-whisper 1.2.1 + PyAV 19 raises TypeError('metadata_errors') if passed a file path."""
    webm_bytes = _make_test_webm_opus_bytes(duration_sec=0.6)
    hindi_surya_top = "हम सूर्य टॉप में फंस गए हैं। हमें तुरंत चिकित्सा सहायता चाहिए।"

    class _FasterWhisperCompatGuard:
        __module__ = "faster_whisper.transcribe"

        def __init__(self) -> None:
            self.feature_extractor = SimpleNamespace(sampling_rate=16000)
            self.received_audio = None

        def transcribe(self, audio, **kwargs):
            if not isinstance(audio, np.ndarray):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
            self.received_audio = audio
            return (
                iter([SimpleNamespace(text=hindi_surya_top, avg_logprob=-0.15, no_speech_prob=0.01)]),
                SimpleNamespace(language="hi", language_probability=0.98, duration=0.6),
            )

    guard_model = _FasterWhisperCompatGuard()
    handlers._DEFAULT_LOCAL_STORE = _fresh_store()
    client = TestClient(app)

    with patch("backend.whisper_service.get_whisper_model", return_value=guard_model):
        tr_resp = client.post(
            "/transcribe",
            files={"file": ("recording.webm", webm_bytes, "audio/webm;codecs=opus")},
            data={"selected_language": "hi"},
        )

    assert tr_resp.status_code == 200
    tr_body = tr_resp.json()
    assert tr_body["status"] == "transcribed"
    assert tr_body["transcript"] == hindi_surya_top
    assert isinstance(guard_model.received_audio, np.ndarray)
    assert guard_model.received_audio.dtype == np.float32

    ollama_payload = json.dumps(
        {
            "detected_language": "hi",
            "language_confidence": 0.98,
            "language_uncertain": False,
            "english_translation": "We are trapped at Surya Top. We urgently need medical assistance.",
            "village_id": "V08",
            "village": "Surya Top",
            "emergency_type": "medical_emergency",
            "severity": "CRITICAL",
            "people_affected": None,
            "injuries_or_immediate_risks": ["Medical emergency"],
            "road_or_weather_concerns": [],
            "requested_assistance": "Medical assistance",
            "missing_info": ["people_affected"],
            "recommended_resource_kind": "ambulance",
            "protocol_topic": "medical_emergency",
            "summary": "Critical medical emergency at Surya Top.",
        }
    )
    mock_get = MagicMock()
    mock_get.return_value.status_code = 200
    mock_get.return_value.raise_for_status.return_value = None
    mock_get.return_value.json.return_value = {"models": [{"name": "qwen2.5:3b"}]}

    mock_post = MagicMock()
    mock_post.return_value.status_code = 200
    mock_post.return_value.raise_for_status.return_value = None
    mock_post.return_value.json.return_value = {"message": {"content": ollama_payload}}

    with (
        patch("backend.voice_interpreter.httpx.get", mock_get),
        patch("backend.voice_interpreter.httpx.post", mock_post),
    ):
        tl_resp = client.post(
            "/translate",
            json={"text": tr_body["transcript"], "selected_language": tr_body["detected_language"]},
        )

    assert tl_resp.status_code == 200
    tl_body = tl_resp.json()
    assert tl_body["translation"]["english_translation"] == (
        "We are trapped at Surya Top. We urgently need medical assistance."
    )
    assert tl_body["extraction"]["village"] == "Surya Top"
    assert tl_body["extraction"]["village_id"] == "V08"
