"""Local Whisper speech-to-text service using faster-whisper.

Runs locally on the backend (no OpenAI cloud API calls, no SageMaker/OpenSearch).
Supports WebM/Opus, OGG, MP4/M4A, WAV, and MP3 browser recordings decoded via PyAV.
"""

from __future__ import annotations

import gc
import inspect
import io
import itertools
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, Field

DEFAULT_WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "small")
DEFAULT_WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
DEFAULT_WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
MAX_AUDIO_BYTES = int(os.getenv("WHISPER_MAX_AUDIO_BYTES", str(25 * 1024 * 1024)))

_MODEL_LOCK = threading.Lock()
_CACHED_MODELS: Dict[Tuple[str, str, str], Any] = {}


class EmptyAudioError(ValueError):
    """Raised when uploaded audio is empty or missing."""


class AudioDecodeError(ValueError):
    """Raised when uploaded audio cannot be decoded by faster-whisper / PyAV."""


class WhisperUnavailableError(RuntimeError):
    """Raised when faster-whisper or its model weights cannot be initialized."""


class WhisperTranscriptionResult(BaseModel):
    status: str  # "transcribed" | "no_speech"
    transcript: str
    whisper_language: str
    language_probability: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    duration_sec: float = Field(default=0.0, ge=0.0)
    model_size: str
    provider: str = "faster-whisper"
    no_speech_probability: float = Field(default=0.0, ge=0.0, le=1.0)
    note: Optional[str] = None


def _is_faster_whisper_installed() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except ImportError:
        return False


def get_whisper_status() -> Dict[str, Any]:
    """Return safe runtime availability metadata for local faster-whisper STT."""
    installed = _is_faster_whisper_installed()
    with _MODEL_LOCK:
        loaded_models = [f"{m}:{d}/{c}" for (m, d, c) in _CACHED_MODELS.keys()]
    return {
        "installed": installed,
        "provider": "faster-whisper",
        "model_size": DEFAULT_WHISPER_MODEL_SIZE,
        "device": DEFAULT_WHISPER_DEVICE,
        "compute_type": DEFAULT_WHISPER_COMPUTE_TYPE,
        "loaded_models": loaded_models,
        "supported_languages": ["auto", "hi", "en", "hinglish"],
    }


def get_whisper_model(
    model_size: str = DEFAULT_WHISPER_MODEL_SIZE,
    device: str = DEFAULT_WHISPER_DEVICE,
    compute_type: str = DEFAULT_WHISPER_COMPUTE_TYPE,
) -> Any:
    """Lazy-load and cache a local faster-whisper WhisperModel."""
    key = (model_size, device, compute_type)
    with _MODEL_LOCK:
        existing = _CACHED_MODELS.get(key)
        if existing is not None:
            return existing
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise WhisperUnavailableError(
                "faster-whisper is not installed in the backend environment. "
                "Install it with `pip install faster-whisper`."
            ) from exc

        try:
            model = WhisperModel(model_size, device=device, compute_type=compute_type)
        except Exception as exc:
            raise WhisperUnavailableError(
                f"Failed to load faster-whisper model '{model_size}' ({device}/{compute_type}): {exc}"
            ) from exc

        _CACHED_MODELS[key] = model
        return model


def _infer_audio_suffix(filename: Optional[str], content_type: Optional[str]) -> str:
    if filename:
        ext = Path(filename).suffix.lower()
        if ext in {".webm", ".opus", ".ogg", ".wav", ".mp4", ".m4a", ".mp3", ".flac"}:
            return ext
    ctype = (content_type or "").lower()
    if "webm" in ctype:
        return ".webm"
    if "ogg" in ctype or "opus" in ctype:
        return ".ogg"
    if "mp4" in ctype or "m4a" in ctype:
        return ".m4a"
    if "wav" in ctype:
        return ".wav"
    if "mpeg" in ctype or "mp3" in ctype:
        return ".mp3"
    return ".webm"


def _resolve_whisper_language_arg(selected_language: str) -> Optional[str]:
    norm = (selected_language or "auto").strip().lower()
    if norm in ("hi", "en"):
        return norm
    # For "auto" or "hinglish", allow Whisper automatic language detection
    return None


def _segment_confidence(seg: Any) -> float:
    avg_logprob = getattr(seg, "avg_logprob", None)
    if avg_logprob is None:
        return 0.75
    try:
        prob = math.exp(float(avg_logprob))
    except (OverflowError, TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, prob))


def _is_decode_failure(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if any(
        tok in name
        for tok in ("averror", "invaliddataerror", "eof", "valueerror", "decode")
    ):
        return True
    return any(
        tok in msg
        for tok in (
            "invalid data",
            "could not find codec",
            "moov atom",
            "ebml",
            "corrupt",
            "end of file",
            "unsupported",
            "no audio",
        )
    )


def _is_real_whisper_model(model: Any) -> bool:
    module = getattr(type(model), "__module__", "") or ""
    return module.startswith("faster_whisper") or hasattr(model, "feature_extractor")


def _filter_transcribe_kwargs(
    model: Any, transcribe_kwargs: Dict[str, Any]
) -> Dict[str, Any]:
    """Filter kwargs only when a lightweight test double has a narrower signature."""
    try:
        sig = inspect.signature(model.transcribe)
    except (TypeError, ValueError):
        return transcribe_kwargs
    params = sig.parameters.values()
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
        return transcribe_kwargs
    accepted = {p.name for p in params}
    return {k: v for k, v in transcribe_kwargs.items() if k in accepted}


def decode_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    sampling_rate: int = 16000,
) -> Tuple[np.ndarray, float]:
    """Decode browser audio bytes (WebM/Opus, OGG, WAV, M4A, MP3) via PyAV.

    Avoids faster_whisper.audio.decode_audio's `av.open(..., metadata_errors="ignore")`
    call, which raises TypeError on PyAV >= 19. Returns `(float32_mono_waveform, duration_sec)`.
    """
    try:
        import av
    except ImportError as exc:
        raise WhisperUnavailableError(
            "PyAV (`av`) is required to decode uploaded browser audio."
        ) from exc

    resampler = av.audio.resampler.AudioResampler(
        format="s16",
        layout="mono",
        rate=sampling_rate,
    )
    raw_buffer = io.BytesIO()
    dtype = None

    def _safe_frames(frame_iter: Iterable[Any]) -> Iterable[Any]:
        iterator = iter(frame_iter)
        while True:
            try:
                yield next(iterator)
            except StopIteration:
                break
            except av.error.InvalidDataError:
                continue

    def _group_audio_frames(frame_iter: Iterable[Any], num_samples: int = 500000) -> Iterable[Any]:
        fifo = av.audio.fifo.AudioFifo()
        for frame in frame_iter:
            frame.pts = None
            fifo.write(frame)
            if fifo.samples >= num_samples:
                yield fifo.read()
        if fifo.samples > 0:
            yield fifo.read()

    try:
        with av.open(io.BytesIO(audio_bytes), mode="r") as container:
            if not container.streams.audio:
                raise AudioDecodeError("Uploaded audio contains no audio stream.")
            frames = _safe_frames(container.decode(audio=0))
            grouped = _group_audio_frames(frames)
            resampled = (
                out_frame
                for in_frame in itertools.chain(grouped, [None])
                for out_frame in resampler.resample(in_frame)
            )
            for frame in resampled:
                array = frame.to_ndarray()
                dtype = array.dtype
                raw_buffer.write(array.tobytes())
    except AudioDecodeError:
        raise
    except TypeError as exc:
        raise AudioDecodeError(
            f"PyAV could not open uploaded audio ({_infer_audio_suffix(filename, content_type)}): {exc}"
        ) from exc
    except Exception as exc:
        raise AudioDecodeError(
            f"Could not decode uploaded audio ({_infer_audio_suffix(filename, content_type)}): {exc}"
        ) from exc
    finally:
        del resampler
        gc.collect()

    byte_view = raw_buffer.getbuffer()
    if dtype is None or len(byte_view) == 0:
        raise AudioDecodeError("Uploaded audio decoded to 0 audio samples.")

    pcm = np.frombuffer(byte_view, dtype=dtype).reshape(-1)
    audio = (pcm.astype(np.float32) / 32768.0).copy()
    duration_sec = len(audio) / float(sampling_rate)
    return audio, duration_sec


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: Optional[str] = "recording.webm",
    content_type: Optional[str] = "audio/webm",
    selected_language: str = "auto",
    model_size: str = DEFAULT_WHISPER_MODEL_SIZE,
    model_override: Optional[Any] = None,
    model_loader: Optional[Callable[[], Any]] = None,
) -> WhisperTranscriptionResult:
    """Transcribe browser-recorded audio bytes locally using faster-whisper."""
    if not audio_bytes:
        raise EmptyAudioError("Uploaded audio file is empty (0 bytes).")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise EmptyAudioError(
            f"Uploaded audio exceeds maximum allowed size ({MAX_AUDIO_BYTES // (1024 * 1024)} MB)."
        )

    if model_override is not None:
        model = model_override
    elif model_loader is not None:
        model = model_loader()
    else:
        model = get_whisper_model(model_size=model_size)

    suffix = _infer_audio_suffix(filename, content_type)
    whisper_lang_arg = _resolve_whisper_language_arg(selected_language)

    transcribe_kwargs: Dict[str, Any] = {
        "language": whisper_lang_arg,
        "beam_size": 5,
        "condition_on_previous_text": False,
        "vad_filter": True,
    }
    call_kwargs = _filter_transcribe_kwargs(model, transcribe_kwargs)

    decoded_duration_sec = 0.0
    tmp_path: Optional[Path] = None
    try:
        if _is_real_whisper_model(model):
            # Decode directly via PyAV into a 16kHz mono float32 ndarray so
            # faster_whisper.transcribe skips faster_whisper.audio.decode_audio().
            audio_input: Any
            audio_input, decoded_duration_sec = decode_audio_bytes(
                audio_bytes,
                filename=filename,
                content_type=content_type,
                sampling_rate=16000,
            )
        else:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(audio_bytes)
                tmp_path = Path(tmp.name)
            audio_input = str(tmp_path)

        segments_iter, info = model.transcribe(audio_input, **call_kwargs)
        segments: List[Any] = list(segments_iter) if isinstance(segments_iter, Iterable) else []
    except (EmptyAudioError, AudioDecodeError, WhisperUnavailableError):
        raise
    except Exception as exc:
        if _is_decode_failure(exc):
            raise AudioDecodeError(
                f"Could not decode uploaded audio ({suffix}): {exc}"
            ) from exc
        raise WhisperUnavailableError(f"Whisper transcription failed: {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    raw_texts = [str(getattr(seg, "text", "") or "").strip() for seg in segments]
    transcript = " ".join(t for t in raw_texts if t).strip()

    info_lang = str(getattr(info, "language", "") or (whisper_lang_arg or "unknown")).strip().lower()
    info_lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
    info_lang_prob = max(0.0, min(1.0, info_lang_prob))
    duration_sec = max(decoded_duration_sec, float(getattr(info, "duration", 0.0) or 0.0))

    no_speech_probs = [
        float(getattr(seg, "no_speech_prob", 0.0) or 0.0) for seg in segments
    ]
    avg_no_speech = (
        sum(no_speech_probs) / len(no_speech_probs) if no_speech_probs else 0.0
    )

    # Handle silence or unintelligible noise without fabricating text
    if not transcript or (no_speech_probs and avg_no_speech >= 0.88 and len(transcript) < 4):
        return WhisperTranscriptionResult(
            status="no_speech",
            transcript="",
            whisper_language=info_lang or "unknown",
            language_probability=round(info_lang_prob, 2),
            confidence=0.0,
            duration_sec=round(duration_sec, 2),
            model_size=model_size,
            no_speech_probability=round(avg_no_speech if no_speech_probs else 1.0, 2),
            note="No intelligible speech detected (silence or very low audio). Please speak clearly and retry.",
        )

    seg_confs = [_segment_confidence(seg) for seg in segments]
    avg_conf = sum(seg_confs) / len(seg_confs) if seg_confs else info_lang_prob
    low_audio_note = (
        "Low transcription confidence (poor audio or background noise); please verify transcript carefully."
        if avg_conf < 0.45 or avg_no_speech > 0.65
        else None
    )

    return WhisperTranscriptionResult(
        status="transcribed",
        transcript=transcript,
        whisper_language=info_lang or "unknown",
        language_probability=round(info_lang_prob, 2),
        confidence=round(max(0.0, min(1.0, avg_conf)), 2),
        duration_sec=round(duration_sec, 2),
        model_size=model_size,
        no_speech_probability=round(avg_no_speech, 2),
        note=low_audio_note,
    )
