import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import districtGraph from "../data/district_graph.json";
import sheltersSeed from "../data/shelters.json";
import { CallForHelpPage } from "../pages/CallForHelpPage";
import type { AudioRecorderAdapter } from "../services/audioRecorder";
import type { SpeechRecognitionAdapter, SpeechRecognitionCallbacks } from "../services/speechRecognition";
import type { Incident, Shelter, VoiceIntakeResponse } from "../types";
import { forecast_supply } from "../utils/supplyForecast";

function makeSampleVoiceResponse(transcript: string, channel: string): VoiceIntakeResponse {
  const incident: Incident = {
    id: "INC-VOICE-TEST1",
    source_message_id: "VOICE-TEST1",
    emergency_type: "hypothermia_frostbite",
    village_id: "V08",
    village: "Surya Top",
    people_affected: 1,
    severity: "CRITICAL",
    recommended_resource_kind: "ambulance",
    protocol_topic: "hypothermia_triage",
    summary: "CRITICAL hypothermia frostbite at Surya Top",
    source_message: transcript,
    english_translation:
      "We Surya Top are stranded in the village, the road is blocked and one patient needs urgent help.",
    translation_status: "translated",
    language: "hinglish",
    language_confidence: 0.95,
    language_uncertain: false,
    intake_channel: channel,
    session_id: "CALL-TEST",
    medical_or_environmental_risks: ["Medical attention / deteriorating patient health"],
    road_or_weather_concerns: ["Road blockage reported"],
    missing_info: [],
    priority_rank: 1,
    status: "human_review",
    needs_human_review: true,
    review_reason: "Escalated to human review after 3 blocked attempt(s): NO_BLOCKED_ROAD_DISPATCH",
    is_simulation: true,
  };

  return {
    is_simulation: true,
    model_mode: "mock",
    incident_id: incident.id,
    incident,
    language_detection: {
      detected_language: "hinglish",
      confidence: 0.95,
      uncertain: false,
      reason: "Detected Hinglish lexical markers.",
      provider: "local_script_lexical_detector",
    },
    translation: {
      original_text: transcript,
      english_translation: incident.english_translation ?? null,
      source_language: "hinglish",
      status: "translated",
      provider: "local_emergency_phrase_translator",
      note: "Translated locally using deterministic emergency lexicon.",
    },
    extraction: {
      village_id: "V08",
      village: "Surya Top",
      emergency_type: "hypothermia_frostbite",
      severity: "CRITICAL",
      people_affected: 1,
      medical_or_environmental_risks: ["Medical attention / deteriorating patient health"],
      road_or_weather_concerns: ["Road blockage reported"],
      missing_info: [],
      recommended_resource_kind: "ambulance",
      protocol_topic: "hypothermia_triage",
    },
    priority_rank: 1,
    recommended_resource: {
      kind: "ambulance",
      available_count: 3,
      total_count: 3,
      candidate_id: "RES-AMB-01",
      availability_status: "available",
    },
    route_constraints: ["ROAD-10 (Shikhar Ridge ↔ Surya Top) blocked (avalanche_debris, alt=none)"],
    cedar_decision: {
      status: "ESCALATED",
      policy_id: null,
      reason: "Escalated after 3 blocked attempt(s): NO_BLOCKED_ROAD_DISPATCH",
      audit_id: null,
    },
    supervisor_approval_status: "human_review_required",
    protocol: {
      found: true,
      id: "PROTO-02",
      topic: "hypothermia_triage",
      title: "Hypothermia and Frostbite Staging",
      text: "[DEMO ONLY] Protect from wind and escalate critical cases.",
      disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
    },
    pipeline_stages: [
      { step: 1, label: "Voice captured", status: "completed" },
      { step: 2, label: "Speech converted to text", status: "completed" },
      { step: 3, label: "Language detected", status: "completed" },
      { step: 4, label: "English translation generated", status: "completed" },
      { step: 5, label: "Incident details extracted", status: "completed" },
      { step: 6, label: "Severity classified", status: "completed" },
      { step: 7, label: "Priority assigned", status: "completed" },
      { step: 8, label: "Resource recommendation generated", status: "completed" },
      { step: 9, label: "Cedar authorization checked", status: "escalated" },
      { step: 10, label: "Supervisor approval requested if necessary", status: "escalated" },
    ],
  };
}

describe("CallForHelpPage & Control Room Integration", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (navigator as unknown as { mediaDevices?: unknown }).mediaDevices;
  });

  it("handles live microphone call flow, stops tracks on End Call, and renders pipeline & response", async () => {
    const stopTrack = vi.fn();
    const fakeStream = {
      getTracks: () => [{ stop: stopTrack }],
    } as unknown as MediaStream;

    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockResolvedValue(fakeStream),
      },
    });

    let activeCallbacks: SpeechRecognitionCallbacks | null = null;
    const fakeAdapter: SpeechRecognitionAdapter = {
      id: "fake_stt",
      displayName: "Fake STT",
      isSupported: () => true,
      start: (_opts, cbs) => {
        activeCallbacks = cbs;
        cbs.onStart?.();
        cbs.onResult?.({
          finalTranscript:
            "Hum Surya Top gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye.",
          interimTranscript: "",
          combinedTranscript:
            "Hum Surya Top gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye.",
          providerConfidence: 0.91,
        });
      },
      stop: () => {
        activeCallbacks?.onEnd?.();
      },
      abort: vi.fn(),
    };

    const transcript =
      "Hum Surya Top gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye.";
    const sampleResp = makeSampleVoiceResponse(transcript, "web_mic");

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/translate")) {
          return new Response(
            JSON.stringify({
              is_simulation: true,
              language_detection: sampleResp.language_detection,
              translation: sampleResp.translation,
            }),
            { status: 200 }
          );
        }
        if (url.endsWith("/voice-intake")) {
          return new Response(JSON.stringify(sampleResp), { status: 200 });
        }
        return new Response("{}", { status: 404 });
      })
    );

    const onCreated = vi.fn();
    const onView = vi.fn();
    const user = userEvent.setup();

    render(
      <CallForHelpPage
        villages={districtGraph.villages}
        onVoiceIncidentCreated={onCreated}
        onViewIncidentInControlRoom={onView}
        speechAdapterFactory={() => fakeAdapter}
      />
    );

    expect(screen.getByText("NEED EMERGENCY ASSISTANCE?")).toBeInTheDocument();
    expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Ready to connect");
    expect(screen.getByTestId("mic-permission-status")).toHaveTextContent("Not requested");

    // Pressing CALL FOR HELP requests mic permission and begins listening
    await user.click(screen.getByRole("button", { name: "CALL FOR HELP" }));

    await waitFor(() => {
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Listening");
      expect(screen.getByTestId("mic-permission-status")).toHaveTextContent("Granted");
      expect(screen.getByLabelText("Original Speech")).toHaveTextContent("Surya Top");
    });

    // End Call stops mic tracks immediately and processes through /voice-intake
    await user.click(screen.getByRole("button", { name: "End Call" }));

    await waitFor(() => {
      expect(stopTrack).toHaveBeenCalledTimes(1);
      expect(onCreated).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Call ended");
      expect(screen.getByLabelText("Emergency Response Panel")).toHaveTextContent(
        "INC-VOICE-TEST1"
      );
      expect(screen.getByLabelText("Emergency Response Panel")).toHaveTextContent("ROAD-10");
    });

    await user.click(screen.getByRole("button", { name: "VIEW INCIDENT IN CONTROL ROOM" }));
    expect(onView).toHaveBeenCalledWith("INC-VOICE-TEST1");
  });

  it("reports microphone permission denial honestly without fake transcripts", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi
          .fn()
          .mockRejectedValue(new DOMException("Permission denied", "NotAllowedError")),
      },
    });

    const fakeAdapter: SpeechRecognitionAdapter = {
      id: "fake_stt",
      displayName: "Fake STT",
      isSupported: () => true,
      start: vi.fn(),
      stop: vi.fn(),
      abort: vi.fn(),
    };

    const user = userEvent.setup();
    render(
      <CallForHelpPage
        villages={districtGraph.villages}
        onVoiceIncidentCreated={vi.fn()}
        onViewIncidentInControlRoom={vi.fn()}
        speechAdapterFactory={() => fakeAdapter}
      />
    );

    await user.click(screen.getByRole("button", { name: "CALL FOR HELP" }));

    await waitFor(() => {
      expect(screen.getByTestId("mic-permission-status")).toHaveTextContent("Denied by browser");
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Microphone unavailable");
      expect(screen.getByRole("alert")).toHaveTextContent(/permission denied/i);
    });
  });

  it("integrates Call for Help tab into App while preserving header and REPLAY mode", async () => {
    const createdIncidents: Incident[] = [];
    const hindiText = "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।";

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";

        if (url.endsWith("/voice-intake") && method === "POST") {
          const resp = makeSampleVoiceResponse(hindiText, "web_typed_fallback");
          resp.incident.language = "hi";
          resp.incident.english_translation =
            "We are stranded in the snow, an elderly person's health is deteriorating here.";
          resp.incident.village = "Unknown";
          resp.incident.village_id = "UNKNOWN";
          createdIncidents.splice(0, createdIncidents.length, resp.incident);
          return new Response(JSON.stringify(resp), { status: 200 });
        }
        if (url.includes("/incidents")) {
          return new Response(
            JSON.stringify({
              is_simulation: true,
              count: createdIncidents.length,
              items: createdIncidents,
            }),
            { status: 200 }
          );
        }
        if (url.includes("/resources")) {
          return new Response(JSON.stringify({ is_simulation: true, count: 0, items: [] }), {
            status: 200,
          });
        }
        if (url.includes("/audit")) {
          return new Response(JSON.stringify({ is_simulation: true, count: 0, items: [] }), {
            status: 200,
          });
        }
        if (url.endsWith("/district-graph")) {
          return new Response(JSON.stringify(districtGraph), { status: 200 });
        }
        if (url.endsWith("/shelters")) {
          const items = (sheltersSeed as Shelter[]).map((s) => ({
            ...s,
            forecast: forecast_supply(s),
          }));
          return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
            status: 200,
          });
        }
        if (url.includes("/protocols/")) {
          return new Response(
            JSON.stringify({
              found: true,
              id: "PROTO-02",
              topic: "hypothermia_triage",
              title: "Hypothermia and Frostbite Staging",
              text: "[DEMO ONLY]",
              disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
            }),
            { status: 200 }
          );
        }
        return new Response("{}", { status: 404 });
      })
    );

    const user = userEvent.setup();
    render(<App />);

    // Existing header remains unchanged
    expect(screen.getByText("Vigilance Control Room")).toBeInTheDocument();
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("MODE: REPLAY");

    await user.click(screen.getByRole("button", { name: "CALL FOR HELP" }));

    expect(screen.getByText("LIVE CALL TRANSCRIPTION")).toBeInTheDocument();
    expect(screen.getByText("NOT recorded from microphone")).toBeInTheDocument();

    // Use clearly labeled typed fallback to test Hindi intake end-to-end
    await user.click(screen.getByRole("button", { name: "Hindi Sample" }));
    await user.click(screen.getByRole("button", { name: "Process Typed Message" }));

    await waitFor(() => {
      const pipeline = screen.getByLabelText("Live Triage Pipeline");
      expect(within(pipeline).getByText(/skipped — typed fallback/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "VIEW INCIDENT IN CONTROL ROOM" })).toBeInTheDocument();
    });

    // Navigate directly to Incidents & Protocols with voice incident selected
    await user.click(screen.getByRole("button", { name: "VIEW INCIDENT IN CONTROL ROOM" }));

    await waitFor(() => {
      const detail = screen.getByLabelText("Extracted Incident Information");
      expect(within(detail).getByText(hindiText)).toBeInTheDocument();
      expect(
        within(detail).getByText(
          "We are stranded in the snow, an elderly person's health is deteriorating here."
        )
      ).toBeInTheDocument();
    });
  });

  it("captures audio via MediaRecorder, transcribes via POST /transcribe, translates via Ollama, and requires caller confirmation before triage", async () => {
    const stopTrack = vi.fn();
    const fakeStream = {
      getTracks: () => [{ stop: stopTrack }],
    } as unknown as MediaStream;

    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockResolvedValue(fakeStream),
      },
    });

    const fakeBlob = new Blob(["WEBM_OPUS_TEST_AUDIO"], { type: "audio/webm;codecs=opus" });
    const fakeRecorder: AudioRecorderAdapter = {
      id: "fake_recorder",
      displayName: "Fake MediaRecorder",
      isSupported: () => true,
      getPreferredMimeType: () => "audio/webm;codecs=opus",
      start: vi.fn(),
      stop: vi.fn().mockResolvedValue({
        blob: fakeBlob,
        mimeType: "audio/webm;codecs=opus",
        filename: "emergency-recording.webm",
        sizeBytes: fakeBlob.size,
      }),
      abort: vi.fn(),
    };

    const hindiTranscript = "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।";
    const englishTranslation =
      "We are stranded in the snow, an elderly person's health is deteriorating here.";

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/transcribe")) {
        expect(init?.method).toBe("POST");
        expect(init?.body).toBeInstanceOf(FormData);
        return new Response(
          JSON.stringify({
            is_simulation: true,
            status: "transcribed",
            transcript: hindiTranscript,
            whisper_language: "hi",
            detected_language: "hi",
            language_probability: 0.97,
            confidence: 0.91,
            duration_sec: 4.1,
            model_size: "small",
            provider: "faster-whisper",
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/translate")) {
        return new Response(
          JSON.stringify({
            is_simulation: true,
            language_detection: {
              detected_language: "hi",
              confidence: 0.97,
              uncertain: false,
              reason: "Interpreted by ollama (llama3.2:1b).",
              provider: "ollama:llama3.2:1b",
            },
            translation: {
              original_text: hindiTranscript,
              english_translation: englishTranslation,
              source_language: "hi",
              status: "translated",
              provider: "ollama:llama3.2:1b",
              note: "Translated and extracted by ollama (llama3.2:1b).",
            },
            extraction: {
              village_id: "UNKNOWN",
              village: "Unknown",
              emergency_type: "hypothermia_frostbite",
              severity: "CRITICAL",
              people_affected: 1,
              medical_or_environmental_risks: ["Elderly person deteriorating"],
              injuries_or_immediate_risks: ["Elderly person deteriorating"],
              road_or_weather_concerns: ["Stranded in snow"],
              requested_assistance: "Medical assistance",
              missing_info: ["location"],
              recommended_resource_kind: "ambulance",
              protocol_topic: "hypothermia_triage",
            },
            interpreter: {
              requested_provider: "auto",
              provider_used: "ollama",
              model_used: "llama3.2:1b",
              fallback_used: false,
              note: null,
              summary: "Critical elderly patient stranded in snow (location unknown).",
            },
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/voice-intake")) {
        const parsedBody = JSON.parse(String(init?.body ?? "{}"));
        expect(parsedBody.caller_verified).toBe(true);
        const resp = makeSampleVoiceResponse(hindiTranscript, "web_mic");
        resp.incident.village = "Unknown";
        resp.incident.village_id = "UNKNOWN";
        resp.extraction.village = "Unknown";
        resp.extraction.village_id = "UNKNOWN";
        resp.extraction.missing_info = ["location"];
        return new Response(JSON.stringify(resp), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onCreated = vi.fn();
    const user = userEvent.setup();

    render(
      <CallForHelpPage
        villages={districtGraph.villages}
        onVoiceIncidentCreated={onCreated}
        onViewIncidentInControlRoom={vi.fn()}
        audioRecorderFactory={() => fakeRecorder}
      />
    );

    // Permission is NOT requested before clicking record
    expect(screen.getByTestId("mic-permission-status")).toHaveTextContent("Not requested");

    await user.click(screen.getByRole("button", { name: "CALL FOR HELP" }));
    await waitFor(() => {
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Recording audio");
      expect(screen.getByTestId("mic-permission-status")).toHaveTextContent("Granted");
    });

    // Stopping triggers /transcribe + /translate, pauses at Human Verification (no auto-dispatch)
    await user.click(screen.getByRole("button", { name: "End Call" }));

    await waitFor(() => {
      expect(stopTrack).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent(
        "Awaiting caller confirmation"
      );
      expect(screen.getByLabelText("Original Speech")).toHaveTextContent(hindiTranscript);
      expect(screen.getByLabelText("English Translation")).toHaveTextContent(englishTranslation);
      expect(screen.getByLabelText("AI Incident Understanding")).toHaveTextContent(
        /Unknown \(UNKNOWN\)/i
      );
      expect(screen.getByLabelText("AI Incident Understanding")).toHaveTextContent(
        /Medical assistance/i
      );
      expect(screen.getByLabelText("Caller Verification Required")).toBeInTheDocument();
    });

    // Confirming submits to /voice-intake (no automatic dispatch before confirmation)
    expect(onCreated).not.toHaveBeenCalled();
    await user.click(
      screen.getByRole("button", { name: /Confirm Extracted Details & Submit to Triage/i })
    );

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("call-state-badge")).toHaveTextContent("Call ended");
    });
  });

  it("handles empty audio and failed Whisper transcription with clear error and retry controls", async () => {
    const fakeStream = {
      getTracks: () => [{ stop: vi.fn() }],
    } as unknown as MediaStream;

    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockResolvedValue(fakeStream),
      },
    });

    const emptyBlob = new Blob([], { type: "audio/webm" });
    const nonEmptyBlob = new Blob(["WEBM_AUDIO"], { type: "audio/webm" });
    const stopMock = vi
      .fn()
      .mockResolvedValueOnce({
        blob: emptyBlob,
        mimeType: "audio/webm",
        filename: "empty.webm",
        sizeBytes: 0,
      })
      .mockResolvedValueOnce({
        blob: nonEmptyBlob,
        mimeType: "audio/webm",
        filename: "retry.webm",
        sizeBytes: nonEmptyBlob.size,
      });

    const fakeRecorder: AudioRecorderAdapter = {
      id: "fake_recorder",
      displayName: "Fake MediaRecorder",
      isSupported: () => true,
      getPreferredMimeType: () => "audio/webm",
      start: vi.fn(),
      stop: stopMock,
      abort: vi.fn(),
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            error: "Whisper unavailable",
            details: "faster-whisper model weights not found",
          }),
          { status: 503 }
        )
      )
    );

    const user = userEvent.setup();
    render(
      <CallForHelpPage
        villages={districtGraph.villages}
        onVoiceIncidentCreated={vi.fn()}
        onViewIncidentInControlRoom={vi.fn()}
        audioRecorderFactory={() => fakeRecorder}
      />
    );

    // 1. Empty audio -> immediate clear error & Retry Recording
    await user.click(screen.getByRole("button", { name: "CALL FOR HELP" }));
    await user.click(screen.getByRole("button", { name: "End Call" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/empty \(0 bytes\)/i);
      expect(screen.getByRole("button", { name: "Retry Recording" })).toBeInTheDocument();
    });

    // 2. Retry Recording -> failed backend Whisper -> shows Retry Transcription control
    await user.click(screen.getByRole("button", { name: "Retry Recording" }));
    await user.click(screen.getByRole("button", { name: "End Call" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/faster-whisper model weights not found/i);
      expect(screen.getByRole("button", { name: "Retry Transcription" })).toBeInTheDocument();
    });
  });
});
