"""Local HTTP API server bridging Vigilance Lambda handlers for the React dashboard.

Delegates `/surge`, `/incidents`, `/resources`, `/audit`, `/approve`, and `/guard`
directly to `backend.handlers` without modifying Prompts 1-3 handler contracts,
and exposes read-only local state views for `/district-graph`, `/shelters`, and
`/protocols`.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from backend.generate_data import DEFAULT_DATA_DIR
from backend.handlers import (
    approval_handler,
    audit_handler,
    get_store,
    guard_handler,
    incidents_handler,
    resources_handler,
    surge_handler,
)
from backend.model_provider import LiveBedrockDisabledError
from backend.operations import forecast_supply, get_protocol, list_protocols
from backend.voice_intake import (
    TranslateRequest,
    VoiceIntakeRequest,
    VoiceVerifyRequest,
    detect_language,
    process_voice_intake,
    translate_and_extract_transcript,
    verify_voice_incident,
)
from backend.voice_interpreter import get_llm_status
from backend.whisper_service import (
    AudioDecodeError,
    EmptyAudioError,
    WhisperUnavailableError,
    get_whisper_status,
    transcribe_audio_bytes,
)

app = FastAPI(
    title="Vigilance Local Control-Room API",
    description="Simulation-only local API wrapping Vigilance Lambda handlers.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _lambda_to_json_response(lambda_resp: Dict[str, Any]) -> JSONResponse:
    status_code = int(lambda_resp.get("statusCode", 200))
    raw_body = lambda_resp.get("body", "{}")
    content = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
    return JSONResponse(status_code=status_code, content=content)


async def _raw_body_str(request: Request) -> str:
    raw = await request.body()
    return raw.decode("utf-8") if raw else "{}"


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "is_simulation": True,
        "default_mode": "replay",
    }


@app.get("/llm-status")
def llm_status() -> Dict[str, Any]:
    """Return Gemini API flag, reachable local Ollama models, and Whisper STT status."""
    status = get_llm_status()
    status["whisper"] = get_whisper_status()
    return status


@app.post("/transcribe")
async def post_transcribe(
    file: Optional[UploadFile] = File(default=None),
    audio: Optional[UploadFile] = File(default=None),
    selected_language: str = Form(default="auto"),
) -> JSONResponse:
    """Transcribe browser-recorded audio locally with faster-whisper (no dispatch)."""
    upload = file or audio
    if upload is None:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing audio file", "details": "Upload multipart field 'file' or 'audio'."},
        )

    audio_bytes = await upload.read()
    try:
        result = transcribe_audio_bytes(
            audio_bytes,
            filename=upload.filename,
            content_type=upload.content_type,
            selected_language=selected_language,
        )
    except EmptyAudioError as exc:
        return JSONResponse(status_code=400, content={"error": "Empty or oversized audio", "details": str(exc)})
    except AudioDecodeError as exc:
        return JSONResponse(status_code=422, content={"error": "Audio decode failed", "details": str(exc)})
    except WhisperUnavailableError as exc:
        return JSONResponse(status_code=503, content={"error": "Whisper unavailable", "details": str(exc)})

    detection = (
        detect_language(result.transcript, selected_language)
        if result.transcript
        else None
    )
    return JSONResponse(
        status_code=200,
        content={
            "is_simulation": True,
            **result.model_dump(),
            "detected_language": (
                detection.detected_language
                if detection is not None
                else result.whisper_language
            ),
            "language_detection": detection.model_dump() if detection is not None else None,
        },
    )


@app.post("/surge")
async def post_surge(request: Request) -> JSONResponse:
    body = await _raw_body_str(request)
    return _lambda_to_json_response(surge_handler({"body": body}))


@app.get("/incidents")
def get_incidents(status: Optional[str] = None) -> JSONResponse:
    params = {"status": status} if status else {}
    return _lambda_to_json_response(incidents_handler({"queryStringParameters": params}))


@app.get("/resources")
def get_resources(kind: Optional[str] = None, status: Optional[str] = None) -> JSONResponse:
    params: Dict[str, str] = {}
    if kind:
        params["kind"] = kind
    if status:
        params["status"] = status
    return _lambda_to_json_response(resources_handler({"queryStringParameters": params}))


@app.get("/audit")
def get_audit(cedar_result: Optional[str] = None) -> JSONResponse:
    params = {"cedar_result": cedar_result} if cedar_result else {}
    return _lambda_to_json_response(audit_handler({"queryStringParameters": params}))


@app.post("/approve")
async def post_approve(request: Request) -> JSONResponse:
    body = await _raw_body_str(request)
    return _lambda_to_json_response(approval_handler({"body": body}))


@app.post("/guard")
async def post_guard(request: Request) -> JSONResponse:
    body = await _raw_body_str(request)
    return _lambda_to_json_response(guard_handler({"body": body}))


@app.get("/district-graph")
def get_district_graph() -> Dict[str, Any]:
    store = get_store()
    graph_path = DEFAULT_DATA_DIR / "district_graph.json"
    graph_raw = json.loads(graph_path.read_text(encoding="utf-8"))
    roads = sorted(store.scan("Roads"), key=lambda r: str(r.get("id", "")))
    return {
        "is_simulation": True,
        "district_name": graph_raw.get("district_name", "Rudragiri Hill District (Simulation)"),
        "seed": graph_raw.get("seed", 42),
        "villages": graph_raw.get("villages", []),
        "roads": roads or graph_raw.get("roads", []),
    }


@app.get("/shelters")
def get_shelters() -> Dict[str, Any]:
    store = get_store()
    shelters = sorted(store.scan("Shelters"), key=lambda s: str(s.get("id", "")))
    enriched = [{**s, "forecast": forecast_supply(s)} for s in shelters]
    return {
        "is_simulation": True,
        "count": len(enriched),
        "items": enriched,
    }


@app.get("/protocols")
def get_all_protocols() -> Dict[str, Any]:
    store = get_store()
    items = list_protocols(store=store)
    return {
        "is_simulation": True,
        "count": len(items),
        "items": items,
    }


@app.get("/protocols/{topic}")
def get_single_protocol(topic: str) -> Dict[str, Any]:
    store = get_store()
    return get_protocol(topic, store=store)


@app.post("/translate")
async def post_translate(request: Request) -> JSONResponse:
    try:
        raw = await _raw_body_str(request)
        req = TranslateRequest.model_validate_json(raw)
    except (ValidationError, ValueError) as exc:
        return JSONResponse(status_code=400, content={"error": "Invalid translation request", "details": str(exc)})

    return JSONResponse(
        status_code=200,
        content=translate_and_extract_transcript(req),
    )


@app.post("/voice-intake/verify")
async def post_voice_verify(request: Request) -> JSONResponse:
    try:
        raw = await _raw_body_str(request)
        req = VoiceVerifyRequest.model_validate_json(raw)
    except (ValidationError, ValueError) as exc:
        return JSONResponse(status_code=400, content={"error": "Invalid verification payload", "details": str(exc)})

    try:
        result = verify_voice_incident(req, get_store())
    except KeyError as exc:
        return JSONResponse(status_code=404, content={"error": "Incident not found", "details": str(exc)})

    return JSONResponse(status_code=200, content=result)


@app.post("/voice-intake")
async def post_voice_intake(request: Request) -> JSONResponse:
    try:
        raw = await _raw_body_str(request)
        req = VoiceIntakeRequest.model_validate_json(raw)
    except (ValidationError, ValueError) as exc:
        return JSONResponse(status_code=400, content={"error": "Invalid voice intake request", "details": str(exc)})

    try:
        result = process_voice_intake(req, get_store())
    except LiveBedrockDisabledError as exc:
        return JSONResponse(status_code=503, content={"error": "Live Bedrock disabled", "details": str(exc)})

    return JSONResponse(status_code=200, content=result)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.local_server:app", host="127.0.0.1", port=8000, reload=False)
