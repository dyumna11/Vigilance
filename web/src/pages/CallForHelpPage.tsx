import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchLlmStatus, submitVoiceIntake } from "../api/client";
import { WaveformVisualizer } from "../components/WaveformVisualizer";
import {
  createBrowserSpeechRecognitionAdapter,
  getBrowserSpeechSupport,
  getSpeechLanguageHint,
  type SpeechRecognitionAdapter,
} from "../services/speechRecognition";
import {
  createBackendTranslationService,
  type TranslationServiceAdapter,
} from "../services/translationService";
import type {
  InterpreterProvider,
  LanguageDetectionResult,
  LlmStatusResponse,
  PipelineStage,
  PipelineStageStatus,
  TranslationResult,
  Village,
  VoiceIntakeResponse,
  VoiceLanguageOption,
} from "../types";

export type CallState =
  | "ready"
  | "requesting_permission"
  | "listening"
  | "processing"
  | "ended"
  | "error";

export type MicPermissionState = "not_requested" | "granted" | "denied" | "unavailable";

interface CallForHelpPageProps {
  villages: Village[];
  onVoiceIncidentCreated: (response: VoiceIntakeResponse) => void;
  onViewIncidentInControlRoom: (incidentId: string) => void;
  speechAdapterFactory?: () => SpeechRecognitionAdapter;
  translationServiceFactory?: () => TranslationServiceAdapter;
}

const CALL_STATE_LABELS: Record<CallState, string> = {
  ready: "Ready to connect",
  requesting_permission: "Requesting microphone permission",
  listening: "Listening",
  processing: "Processing speech",
  ended: "Call ended",
  error: "Microphone unavailable / error",
};

const MIC_PERMISSION_LABELS: Record<MicPermissionState, string> = {
  not_requested: "Not requested",
  granted: "Granted (active on call)",
  denied: "Denied by browser",
  unavailable: "Unavailable",
};

const STAGE_LABELS: string[] = [
  "Voice captured",
  "Speech converted to text",
  "Language detected",
  "English translation generated",
  "Incident details extracted",
  "Severity classified",
  "Priority assigned",
  "Resource recommendation generated",
  "Cedar authorization checked",
  "Supervisor approval requested if necessary",
];

function makeInitialStages(): PipelineStage[] {
  return STAGE_LABELS.map((label, idx) => ({
    step: idx + 1,
    label,
    status: "waiting",
  }));
}

function generateSessionId(): string {
  const rand = Math.random().toString(16).slice(2, 8).toUpperCase();
  return `CALL-${rand}`;
}

function formatDuration(totalSec: number): string {
  const clamped = Math.max(0, Math.floor(totalSec));
  const mins = String(Math.floor(clamped / 60)).padStart(2, "0");
  const secs = String(clamped % 60).padStart(2, "0");
  return `${mins}:${secs}`;
}

function formatLanguageLabel(code: string): string {
  switch ((code || "").toLowerCase()) {
    case "hi":
      return "Hindi";
    case "en":
      return "English";
    case "hinglish":
      return "Hinglish";
    case "auto":
      return "Auto-detect";
    case "uncertain":
      return "Uncertain";
    default:
      return code || "Unknown";
  }
}

function formatCondition(etype: string): string {
  if (!etype) return "Unknown";
  const cleaned = etype.replace(/_/g, " ");
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function formatStageStatus(status: PipelineStageStatus): string {
  return status.charAt(0).toUpperCase() + status.slice(1);
}

function formatSupervisorStatus(status: string): string {
  switch (status) {
    case "pending_approval":
      return "Pending explicit supervisor approval";
    case "human_review_required":
      return "Human dispatcher review required";
    case "not_required":
      return "Not required (cleared Cedar policies)";
    default:
      return status || "Unknown";
  }
}

const PhoneIcon: React.FC = () => (
  <svg
    viewBox="0 0 24 24"
    width="36"
    height="36"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z" />
  </svg>
);

const MicPrivacyIcon: React.FC = () => (
  <svg
    viewBox="0 0 24 24"
    width="15"
    height="15"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
    <path d="M7 11V7a5 5 0 0 1 10 0v4" />
  </svg>
);

const TYPED_FALLBACK_SAMPLES: Array<{ label: string; lang: VoiceLanguageOption; text: string }> = [
  {
    label: "Hindi Sample",
    lang: "hi",
    text: "हम बर्फ में फंस गए हैं, यहाँ एक बुजुर्ग की तबीयत खराब हो रही है।",
  },
  {
    label: "English Sample",
    lang: "en",
    text: "We are stranded because of heavy snowfall. One person needs medical assistance.",
  },
  {
    label: "Hinglish Sample",
    lang: "hinglish",
    text: "Hum gaon mein phas gaye hain, road block hai aur ek patient ko urgent help chahiye.",
  },
];

export const CallForHelpPage: React.FC<CallForHelpPageProps> = ({
  villages,
  onVoiceIncidentCreated,
  onViewIncidentInControlRoom,
  speechAdapterFactory = createBrowserSpeechRecognitionAdapter,
  translationServiceFactory = createBackendTranslationService,
}) => {
  const speechAdapterRef = useRef<SpeechRecognitionAdapter | null>(null);
  if (!speechAdapterRef.current) {
    speechAdapterRef.current = speechAdapterFactory();
  }
  const translationServiceRef = useRef<TranslationServiceAdapter | null>(null);
  if (!translationServiceRef.current) {
    translationServiceRef.current = translationServiceFactory();
  }

  const supportInfo = useMemo(() => getBrowserSpeechSupport(), []);
  const sortedVillages = useMemo(
    () => [...villages].sort((a, b) => a.name.localeCompare(b.name)),
    [villages]
  );

  const [callState, setCallState] = useState<CallState>("ready");
  const [micPermission, setMicPermission] = useState<MicPermissionState>(
    typeof navigator !== "undefined" && !navigator.mediaDevices?.getUserMedia
      ? "unavailable"
      : "not_requested"
  );
  const [selectedLanguage, setSelectedLanguage] = useState<VoiceLanguageOption>("auto");
  const [villageHint, setVillageHint] = useState<string>("");
  const [locationConsent, setLocationConsent] = useState<boolean>(false);
  const [interpreterProvider, setInterpreterProvider] = useState<InterpreterProvider>("auto");
  const [interpreterModel, setInterpreterModel] = useState<string>("");
  const [llmStatus, setLlmStatus] = useState<LlmStatusResponse | null>(null);

  const [sessionId, setSessionId] = useState<string>(() => generateSessionId());
  const [callStartedAt, setCallStartedAt] = useState<string | null>(null);
  const [durationSec, setDurationSec] = useState<number>(0);
  const [captureMethod, setCaptureMethod] = useState<string>("microphone_web_speech");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [finalTranscript, setFinalTranscript] = useState<string>("");
  const [interimTranscript, setInterimTranscript] = useState<string>("");
  const [sttConfidence, setSttConfidence] = useState<number | null>(null);
  const [languageDetection, setLanguageDetection] = useState<LanguageDetectionResult | null>(null);
  const [translationResult, setTranslationResult] = useState<TranslationResult | null>(null);
  const [isTranslating, setIsTranslating] = useState<boolean>(false);

  const [pipelineStages, setPipelineStages] = useState<PipelineStage[]>(makeInitialStages);
  const [intakeResponse, setIntakeResponse] = useState<VoiceIntakeResponse | null>(null);
  const [isSubmittingIntake, setIsSubmittingIntake] = useState<boolean>(false);

  // Explicit keyboard fallback (never mislabeled as recorded microphone speech)
  const [typedDraft, setTypedDraft] = useState<string>("");

  const [mediaStream, setMediaStream] = useState<MediaStream | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);
  const callStartedMsRef = useRef<number | null>(null);
  const finalTranscriptRef = useRef<string>("");
  const interimTranscriptRef = useRef<string>("");
  const translateDebounceRef = useRef<number | null>(null);
  const userEndedRef = useRef<boolean>(false);

  const languageHintInfo = useMemo(
    () => getSpeechLanguageHint(selectedLanguage),
    [selectedLanguage]
  );

  const stopMediaTracks = useCallback(() => {
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors
        }
      });
      mediaStreamRef.current = null;
    }
    setMediaStream(null);
  }, []);

  const stopTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const cleanupCapture = useCallback(() => {
    userEndedRef.current = true;
    stopTimer();
    if (translateDebounceRef.current !== null) {
      window.clearTimeout(translateDebounceRef.current);
      translateDebounceRef.current = null;
    }
    speechAdapterRef.current?.stop();
    stopMediaTracks();
  }, [stopMediaTracks, stopTimer]);

  // Load safe backend status for Gemini API flag & installed local Ollama models
  useEffect(() => {
    let active = true;
    void fetchLlmStatus()
      .then((status) => {
        if (!active) return;
        setLlmStatus(status);
        setInterpreterModel((prev) => prev || status.ollama.default_model || "");
      })
      .catch(() => {
        // Ignore if backend status check is unavailable (e.g. unit tests)
      });
    return () => {
      active = false;
    };
  }, []);

  // Guaranteed microphone release on unmount
  useEffect(() => {
    return () => {
      stopTimer();
      if (translateDebounceRef.current !== null) {
        window.clearTimeout(translateDebounceRef.current);
      }
      speechAdapterRef.current?.abort();
      if (mediaStreamRef.current) {
        mediaStreamRef.current.getTracks().forEach((t) => {
          try {
            t.stop();
          } catch {
            // Ignore cleanup errors
          }
        });
        mediaStreamRef.current = null;
      }
    };
  }, [stopTimer]);

  const setStageStatus = useCallback((step: number, status: PipelineStageStatus) => {
    setPipelineStages((prev) =>
      prev.map((stage) => (stage.step === step ? { ...stage, status } : stage))
    );
  }, []);

  const runIncrementalTranslation = useCallback(
    async (text: string, lang: VoiceLanguageOption) => {
      const cleaned = text.trim();
      if (!cleaned) return;
      setIsTranslating(true);
      setStageStatus(3, "processing");
      setStageStatus(4, "processing");

      const result = await translationServiceRef.current!.translate(cleaned, lang);
      setLanguageDetection(result.language_detection);
      setTranslationResult(result.translation);
      setIsTranslating(false);

      setStageStatus(3, result.language_detection.uncertain ? "escalated" : "completed");
      setStageStatus(
        4,
        result.translation.status === "translated" ||
          result.translation.status === "not_needed" ||
          result.translation.status === "partial"
          ? "completed"
          : "failed"
      );
    },
    [setStageStatus]
  );

  const scheduleIncrementalTranslation = useCallback(
    (text: string, lang: VoiceLanguageOption) => {
      if (translateDebounceRef.current !== null) {
        window.clearTimeout(translateDebounceRef.current);
      }
      translateDebounceRef.current = window.setTimeout(() => {
        void runIncrementalTranslation(text, lang);
      }, 550);
    },
    [runIncrementalTranslation]
  );

  const runBackendIntake = useCallback(
    async (options: {
      transcript: string;
      method: string;
      sid: string;
      startedAtIso: string | null;
      elapsedSec: number;
      englishTranslation?: string | null;
    }) => {
      const cleaned = options.transcript.trim();
      if (!cleaned) {
        setErrorMessage("No transcript text captured yet. Speak clearly or use the typed fallback.");
        setCallState("error");
        return;
      }

      setIsSubmittingIntake(true);
      setCallState("processing");
      setErrorMessage(null);

      // Mark only stages that actually ran so far
      const isMicrophone = options.method.startsWith("microphone");
      setPipelineStages([
        { step: 1, label: STAGE_LABELS[0], status: isMicrophone ? "completed" : "waiting" },
        { step: 2, label: STAGE_LABELS[1], status: "completed" },
        { step: 3, label: STAGE_LABELS[2], status: "processing" },
        { step: 4, label: STAGE_LABELS[3], status: "processing" },
        { step: 5, label: STAGE_LABELS[4], status: "processing" },
        { step: 6, label: STAGE_LABELS[5], status: "waiting" },
        { step: 7, label: STAGE_LABELS[6], status: "waiting" },
        { step: 8, label: STAGE_LABELS[7], status: "waiting" },
        { step: 9, label: STAGE_LABELS[8], status: "waiting" },
        { step: 10, label: STAGE_LABELS[9], status: "waiting" },
      ]);

      try {
        const resp = await submitVoiceIntake({
          session_id: options.sid,
          channel: isMicrophone ? "web_mic" : "web_typed_fallback",
          capture_method: options.method,
          original_transcript: cleaned,
          english_translation: options.englishTranslation ?? undefined,
          selected_language: selectedLanguage,
          call_duration_sec: options.elapsedSec,
          call_started_at: options.startedAtIso ?? new Date().toISOString(),
          location_consent: locationConsent,
          village_hint: villageHint || null,
          interpreter_provider: interpreterProvider,
          interpreter_model:
            interpreterProvider === "ollama" && interpreterModel ? interpreterModel : null,
        });

        setLanguageDetection(resp.language_detection);
        setTranslationResult(resp.translation);
        setIntakeResponse(resp);

        // Reflect honest stage status: typed fallback did not capture mic audio
        const honestStages = resp.pipeline_stages.map((st) => {
          if (!isMicrophone && st.step === 1) {
            return { ...st, label: "Voice captured (skipped — typed fallback)", status: "waiting" as const };
          }
          return st;
        });
        setPipelineStages(honestStages);
        setCallState("ended");
        onVoiceIncidentCreated(resp);
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to submit transcript to backend triage.";
        setErrorMessage(message);
        setPipelineStages((prev) =>
          prev.map((st) =>
            st.status === "processing" || st.step >= 5 ? { ...st, status: "failed" } : st
          )
        );
        setCallState("error");
      } finally {
        setIsSubmittingIntake(false);
      }
    },
    [
      interpreterModel,
      interpreterProvider,
      locationConsent,
      onVoiceIncidentCreated,
      selectedLanguage,
      villageHint,
    ]
  );

  const resetSession = useCallback((nextCaptureMethod = "microphone_web_speech") => {
    const newSid = generateSessionId();
    setSessionId(newSid);
    setCallStartedAt(null);
    setDurationSec(0);
    callStartedMsRef.current = null;
    setCaptureMethod(nextCaptureMethod);
    setErrorMessage(null);
    setFinalTranscript("");
    setInterimTranscript("");
    finalTranscriptRef.current = "";
    interimTranscriptRef.current = "";
    setSttConfidence(null);
    setLanguageDetection(null);
    setTranslationResult(null);
    setIntakeResponse(null);
    setPipelineStages(makeInitialStages());
    return newSid;
  }, []);

  const handleStartCall = async () => {
    if (callState === "requesting_permission" || callState === "listening") return;

    const newSid = resetSession("microphone_web_speech");
    userEndedRef.current = false;
    setCallState("requesting_permission");

    // 1. Check browser media/speech support honestly
    const adapter = speechAdapterRef.current!;
    if (!adapter.isSupported()) {
      setMicPermission("unavailable");
      setErrorMessage(
        "Web Speech API is unavailable in this browser. Use Chrome/Edge for live microphone speech-to-text, or use the clearly labeled Typed Fallback panel below."
      );
      setStageStatus(1, "failed");
      setCallState("error");
      return;
    }

    // 2. Request microphone permission ONLY on explicit user click
    if (typeof navigator !== "undefined" && navigator.mediaDevices?.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        mediaStreamRef.current = stream;
        setMediaStream(stream);
        setMicPermission("granted");
      } catch (err) {
        const name = err instanceof DOMException ? err.name : "";
        if (name === "NotAllowedError" || name === "PermissionDeniedError") {
          setMicPermission("denied");
          setErrorMessage(
            "Microphone permission denied. Allow microphone access in your browser site settings and press CALL FOR HELP again."
          );
        } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
          setMicPermission("unavailable");
          setErrorMessage(
            "No microphone device was found. Connect a microphone or use the clearly labeled Typed Fallback panel below."
          );
        } else {
          setMicPermission("unavailable");
          setErrorMessage(
            err instanceof Error
              ? `Could not access microphone: ${err.message}`
              : "Could not access microphone."
          );
        }
        setStageStatus(1, "failed");
        setCallState("error");
        return;
      }
    }

    const startedIso = new Date().toISOString();
    setCallStartedAt(startedIso);
    callStartedMsRef.current = Date.now();
    setStageStatus(1, "completed");
    setStageStatus(2, "processing");

    stopTimer();
    timerRef.current = window.setInterval(() => {
      if (callStartedMsRef.current !== null) {
        setDurationSec(Math.floor((Date.now() - callStartedMsRef.current) / 1000));
      }
    }, 500);

    // 3. Start continuous speech recognition
    adapter.start(
      {
        language: selectedLanguage,
        continuous: true,
        interimResults: true,
      },
      {
        onStart: () => {
          setCallState("listening");
        },
        onResult: (evt) => {
          finalTranscriptRef.current = evt.finalTranscript;
          interimTranscriptRef.current = evt.interimTranscript;
          setFinalTranscript(evt.finalTranscript);
          setInterimTranscript(evt.interimTranscript);
          if (evt.providerConfidence !== null) {
            setSttConfidence(evt.providerConfidence);
          }
          if (evt.finalTranscript.trim()) {
            setStageStatus(2, "completed");
            scheduleIncrementalTranslation(evt.finalTranscript, selectedLanguage);
          } else if (evt.interimTranscript.trim()) {
            setStageStatus(2, "processing");
          }
        },
        onError: (err) => {
          if (err.code === "aborted" && userEndedRef.current) {
            return;
          }
          if (err.code === "permission_denied") {
            setMicPermission("denied");
          } else if (err.code === "audio_capture" || err.code === "unsupported") {
            setMicPermission("unavailable");
          }
          setErrorMessage(err.message);
          if (err.code !== "no_speech") {
            setStageStatus(2, "failed");
            stopTimer();
            stopMediaTracks();
            setCallState("error");
          }
        },
        onEnd: () => {
          stopTimer();
          stopMediaTracks();
          if (!userEndedRef.current) {
            const captured = [finalTranscriptRef.current, interimTranscriptRef.current]
              .filter(Boolean)
              .join(" ")
              .trim();
            if (captured) {
              const elapsed = callStartedMsRef.current
                ? Math.max(1, Math.round((Date.now() - callStartedMsRef.current) / 1000))
                : durationSec;
              setDurationSec(elapsed);
              void runBackendIntake({
                transcript: captured,
                method: "microphone_web_speech",
                sid: newSid,
                startedAtIso: startedIso,
                elapsedSec: elapsed,
              });
            } else {
              setCallState((prev) => (prev === "error" ? "error" : "ended"));
            }
          }
        },
      }
    );
  };

  const handleEndCall = async () => {
    const captured = [finalTranscriptRef.current, interimTranscriptRef.current]
      .filter(Boolean)
      .join(" ")
      .trim();
    const elapsed = callStartedMsRef.current
      ? Math.max(0, Math.round((Date.now() - callStartedMsRef.current) / 1000))
      : durationSec;

    cleanupCapture();
    setDurationSec(elapsed);

    if (!captured) {
      setCallState("ended");
      setStageStatus(2, "waiting");
      return;
    }

    setFinalTranscript(captured);
    setInterimTranscript("");
    finalTranscriptRef.current = captured;
    interimTranscriptRef.current = "";

    await runBackendIntake({
      transcript: captured,
      method: "microphone_web_speech",
      sid: sessionId,
      startedAtIso: callStartedAt,
      elapsedSec: elapsed,
      englishTranslation:
        translationResult?.original_text === captured
          ? translationResult.english_translation
          : null,
    });
  };

  const handleProcessTypedFallback = async () => {
    const cleaned = typedDraft.trim();
    if (!cleaned) return;
    cleanupCapture();

    const newSid = resetSession("typed_fallback_not_microphone");
    const startedIso = new Date().toISOString();
    setCallStartedAt(startedIso);
    setFinalTranscript(cleaned);
    finalTranscriptRef.current = cleaned;

    await runBackendIntake({
      transcript: cleaned,
      method: "typed_fallback_not_microphone",
      sid: newSid,
      startedAtIso: startedIso,
      elapsedSec: 0,
    });
  };

  const combinedOriginalTranscript = [finalTranscript, interimTranscript]
    .filter(Boolean)
    .join(" ")
    .trim();

  const isCallActive = callState === "requesting_permission" || callState === "listening";
  const extraction = intakeResponse?.extraction ?? null;
  const cedarDecision = intakeResponse?.cedar_decision ?? null;
  const recommendedResource = intakeResponse?.recommended_resource ?? null;

  return (
    <div className="page-stack voice-page" aria-label="Call for Help Page">
      <div className="voice-proto-notice" role="note">
        <strong>LOCAL BROWSER VOICE PROTOTYPE:</strong> This page captures audio locally in your
        browser for simulation. It is <strong>not</strong> connected to a real telephone number,
        telecom network, or emergency dispatch service.
      </div>

      <div className="voice-layout">
        {/* LEFT COLUMN — CALLER INTERFACE */}
        <section className="panel voice-caller-card" aria-label="Caller Interface">
          <div className="voice-brand-row">
            <span className="pulse-dot" aria-hidden="true" />
            <span className="voice-brand-name">VIGILANCE VOICE INTAKE</span>
            <span className="lang-pill">Simulation</span>
          </div>

          <div className="voice-hero-copy">
            <h2>NEED EMERGENCY ASSISTANCE?</h2>
            <p className="muted">
              Speak in your preferred language. Vigilance will process your distress message.
            </p>
          </div>

          <div className="voice-controls-grid">
            <label className="voice-field">
              <span>Selected Language</span>
              <select
                aria-label="Selected Language"
                className="select-sm"
                value={selectedLanguage}
                onChange={(e) => setSelectedLanguage(e.target.value as VoiceLanguageOption)}
                disabled={isCallActive || isSubmittingIntake}
              >
                <option value="auto">Auto-detect (Hindi / English / Hinglish)</option>
                <option value="hi">Hindi (हिन्दी / hi-IN)</option>
                <option value="en">English (en-IN)</option>
                <option value="hinglish">Hinglish (Mixed Hindi-English)</option>
              </select>
            </label>

            <label className="voice-field">
              <span>District Village (Optional Hint)</span>
              <select
                aria-label="District Village Hint"
                className="select-sm"
                value={villageHint}
                onChange={(e) => setVillageHint(e.target.value)}
                disabled={isCallActive || isSubmittingIntake}
              >
                <option value="">Unknown / Extract from speech</option>
                {sortedVillages.map((v) => (
                  <option key={v.id} value={v.name}>
                    {v.name} ({v.id})
                  </option>
                ))}
              </select>
            </label>

            <label className="voice-field">
              <span>AI Transcript Interpreter (Backend Only)</span>
              <select
                aria-label="AI Interpreter Provider"
                className="select-sm"
                value={interpreterProvider}
                onChange={(e) => setInterpreterProvider(e.target.value as InterpreterProvider)}
                disabled={isCallActive || isSubmittingIntake}
              >
                <option value="auto">
                  Auto (Gemini → Ollama → Local Lexicon)
                </option>
                <option value="ollama">
                  Ollama (Local)
                  {llmStatus
                    ? llmStatus.ollama.reachable
                      ? ` — ${llmStatus.ollama.models.length} model(s)`
                      : " — offline"
                    : ""}
                </option>
                <option value="gemini">
                  Gemini API
                  {llmStatus
                    ? llmStatus.gemini.configured
                      ? ` — ${llmStatus.gemini.default_model}`
                      : " — GEMINI_API_KEY not set"
                    : ""}
                </option>
                <option value="local">Local Deterministic Lexicon (Instant)</option>
              </select>
            </label>

            {interpreterProvider === "ollama" && llmStatus?.ollama.models.length ? (
              <label className="voice-field">
                <span>Ollama Model</span>
                <select
                  aria-label="Ollama Model"
                  className="select-sm"
                  value={interpreterModel}
                  onChange={(e) => setInterpreterModel(e.target.value)}
                  disabled={isCallActive || isSubmittingIntake}
                >
                  {llmStatus.ollama.models.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {interpreterProvider === "gemini" && llmStatus && !llmStatus.gemini.configured && (
              <p className="voice-caveat" role="note">
                <strong>Gemini API key missing:</strong> Set <code>GEMINI_API_KEY</code> on the
                backend server environment and restart it (never put API keys in frontend code).
                Otherwise Vigilance will fall back transparently to the local lexicon.
              </p>
            )}
          </div>

          <label className="voice-consent-row">
            <input
              type="checkbox"
              checked={locationConsent}
              onChange={(e) => setLocationConsent(e.target.checked)}
              disabled={isCallActive || isSubmittingIntake}
            />
            <span>
              Caller consents to sharing location with Vigilance (required by Cedar policy for
              non-CRITICAL incidents)
            </span>
          </label>

          {languageHintInfo.caveat && (
            <p className="voice-caveat" role="note">
              <strong>Language note:</strong> {languageHintInfo.caveat}
            </p>
          )}

          {/* Central Call Action */}
          <div className="voice-cta-wrap">
            <button
              type="button"
              className={`voice-call-btn state-${callState}`}
              onClick={() => void handleStartCall()}
              disabled={isCallActive || isSubmittingIntake}
              aria-label="CALL FOR HELP"
            >
              <PhoneIcon />
              <span>
                {callState === "requesting_permission"
                  ? "CONNECTING..."
                  : callState === "listening"
                    ? "LISTENING"
                    : callState === "processing"
                      ? "PROCESSING..."
                      : "CALL FOR HELP"}
              </span>
            </button>

            <WaveformVisualizer active={callState === "listening"} stream={mediaStream} />

            <div className="voice-status-row" aria-live="polite">
              <span className={`voice-state-pill state-${callState}`} data-testid="call-state-badge">
                <span className="voice-state-dot" aria-hidden="true" />
                {CALL_STATE_LABELS[callState]}
              </span>
              <span className="mono-sm voice-timer" aria-label="Call duration">
                {formatDuration(durationSec)}
              </span>
            </div>

            {isCallActive && (
              <div className="voice-rec-indicator" role="status">
                <span className="rec-dot" aria-hidden="true" />
                Recording / Listening active — microphone is ON
              </div>
            )}

            <button
              type="button"
              className="btn btn-reject voice-end-btn"
              onClick={() => void handleEndCall()}
              disabled={!isCallActive}
            >
              End Call
            </button>
          </div>

          {/* Connection & Microphone Metadata */}
          <dl className="voice-meta-grid">
            <div>
              <dt>Microphone Permission</dt>
              <dd data-testid="mic-permission-status">
                {MIC_PERMISSION_LABELS[micPermission]}
              </dd>
            </div>
            <div>
              <dt>Connection Status</dt>
              <dd>
                {callState === "listening"
                  ? "Active (Local Browser Mic)"
                  : callState === "requesting_permission"
                    ? "Awaiting browser permission"
                    : callState === "processing"
                      ? "Submitting to Vigilance API"
                      : callState === "error"
                        ? "Error / Offline"
                        : callState === "ended"
                          ? "Disconnected"
                          : "Standby (Local Browser)"}
              </dd>
            </div>
            <div>
              <dt>Selected Language</dt>
              <dd>{formatLanguageLabel(selectedLanguage)}</dd>
            </div>
            <div>
              <dt>Speech Engine</dt>
              <dd>
                {supportInfo.supported
                  ? `Web Speech API (${supportInfo.apiName})`
                  : "Unavailable in browser"}
              </dd>
            </div>
          </dl>

          {errorMessage && (
            <div className="voice-error-box" role="alert">
              <strong>Voice Intake Notice:</strong> {errorMessage}
            </div>
          )}

          <div className="voice-privacy-bar">
            <MicPrivacyIcon />
            <span>
              <strong>Microphone Privacy:</strong> Permission is requested only when you press CALL
              FOR HELP. Raw audio is not stored or sent to third-party servers by default. Capture
              stops immediately when you press End Call.
            </span>
          </div>

          <details className="voice-compat-details">
            <summary>Browser Compatibility & Future Telephony Integration</summary>
            <p className="muted-sm">{supportInfo.limitationNote}</p>
            <p className="muted-sm">
              <strong>Provider-backed path:</strong> {supportInfo.futureProviderPath}
            </p>
          </details>

          {/* Clearly labeled typed fallback (never claims text was spoken) */}
          <section className="voice-fallback-box" aria-label="Typed Fallback Input">
            <div className="voice-fallback-head">
              <h3>Typed Fallback Test Input</h3>
              <span className="pill">NOT recorded from microphone</span>
            </div>
            <p className="muted-sm">
              Use this only when a microphone or Web Speech API is unavailable to test the live
              backend translation, extraction, triage, and Cedar pipeline.
            </p>
            <div className="voice-sample-row">
              {TYPED_FALLBACK_SAMPLES.map((sample) => (
                <button
                  key={sample.label}
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={() => {
                    setSelectedLanguage(sample.lang);
                    setTypedDraft(sample.text);
                  }}
                >
                  {sample.label}
                </button>
              ))}
            </div>
            <textarea
              aria-label="Typed fallback distress message"
              className="voice-fallback-textarea"
              rows={2}
              placeholder="Enter a Hindi, English, or Hinglish test message..."
              value={typedDraft}
              onChange={(e) => setTypedDraft(e.target.value)}
            />
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void handleProcessTypedFallback()}
              disabled={!typedDraft.trim() || isSubmittingIntake || isCallActive}
            >
              {isSubmittingIntake ? "Processing via Backend..." : "Process Typed Message"}
            </button>
          </section>
        </section>

        {/* RIGHT COLUMN — TRANSCRIPTION, UNDERSTANDING, PIPELINE & RESPONSE */}
        <div className="voice-right-col">
          {/* LIVE CALL TRANSCRIPTION */}
          <section className="panel" aria-label="LIVE CALL TRANSCRIPTION">
            <div className="panel-header">
              <div>
                <h2>LIVE CALL TRANSCRIPTION</h2>
                <p className="panel-subtitle">
                  Original transcript and English translation are preserved separately.
                </p>
              </div>
              {captureMethod === "typed_fallback_not_microphone" && combinedOriginalTranscript && (
                <span className="badge sev-medium">Typed fallback (not spoken)</span>
              )}
              {isTranslating && <span className="badge sev-high">Translating...</span>}
            </div>

            <div className="voice-transcript-grid">
              <div className="voice-transcript-box" aria-label="Original Speech">
                <div className="voice-box-header">
                  <span className="section-eyebrow">Original Speech</span>
                  {sttConfidence !== null && (
                    <span className="mono-sm muted">
                      STT confidence: {Math.round(sttConfidence * 100)}%
                    </span>
                  )}
                </div>
                {combinedOriginalTranscript ? (
                  <p className="voice-transcript-text">
                    <span>{finalTranscript}</span>
                    {interimTranscript && (
                      <span className="voice-interim">
                        {finalTranscript ? " " : ""}
                        {interimTranscript}
                      </span>
                    )}
                  </p>
                ) : (
                  <p className="muted">
                    {callState === "listening"
                      ? "Listening for speech... words will appear here verbatim."
                      : "Waiting for caller speech. No fake transcription is generated."}
                  </p>
                )}
              </div>

              <div className="voice-transcript-box" aria-label="English Translation">
                <div className="voice-box-header">
                  <span className="section-eyebrow">English Translation</span>
                  {translationResult && (
                    <span
                      className={`status-tag ${
                        translationResult.status === "error" ||
                        translationResult.status === "unavailable"
                          ? "status-human_review"
                          : translationResult.status === "partial"
                            ? "status-pending_approval"
                            : "status-assigned"
                      }`}
                    >
                      {translationResult.status}
                    </span>
                  )}
                </div>
                {translationResult?.english_translation ? (
                  <p className="voice-transcript-text">{translationResult.english_translation}</p>
                ) : (
                  <p className="muted">
                    {translationResult?.note ??
                      "Translation appears here once speech is recognized."}
                  </p>
                )}
                {translationResult?.note && translationResult.english_translation && (
                  <small className="muted-sm">{translationResult.note}</small>
                )}
              </div>
            </div>

            <dl className="voice-info-strip">
              <div>
                <dt>Language Detection</dt>
                <dd>
                  {languageDetection ? (
                    <>
                      <strong>{formatLanguageLabel(languageDetection.detected_language)}</strong>{" "}
                      <span className="mono-sm muted">
                        ({Math.round(languageDetection.confidence * 100)}%)
                      </span>
                      {languageDetection.uncertain && (
                        <span className="voice-uncertain-badge">Uncertain — verify</span>
                      )}
                    </>
                  ) : (
                    <span className="muted">Pending speech</span>
                  )}
                </dd>
              </div>
              <div>
                <dt>Session ID</dt>
                <dd className="mono-sm">{sessionId}</dd>
              </div>
              <div>
                <dt>Call Start Time</dt>
                <dd className="mono-sm">
                  {callStartedAt ? new Date(callStartedAt).toLocaleTimeString() : "—"}
                </dd>
              </div>
              <div>
                <dt>Duration</dt>
                <dd className="mono-sm">{formatDuration(durationSec)}</dd>
              </div>
              <div>
                <dt>Processing State</dt>
                <dd>{CALL_STATE_LABELS[callState]}</dd>
              </div>
            </dl>
          </section>

          {/* AI INCIDENT UNDERSTANDING */}
          <section className="panel" aria-label="AI Incident Understanding">
            <div className="panel-header">
              <div>
                <h2>AI Incident Understanding</h2>
                <p className="panel-subtitle">
                  Structured details extracted conservatively — missing fields remain Unknown.
                </p>
              </div>
              {intakeResponse && (
                <span className="pill pill-mode" data-testid="interpreter-badge">
                  {intakeResponse.interpreter
                    ? `Interpreter: ${intakeResponse.interpreter.provider_used.toUpperCase()}${
                        intakeResponse.interpreter.model_used
                          ? ` (${intakeResponse.interpreter.model_used})`
                          : ""
                      }${intakeResponse.interpreter.fallback_used ? " • fallback" : ""}`
                    : `Model: ${intakeResponse.model_mode.toUpperCase()} (Simulated / No Live Bedrock)`}
                </span>
              )}
            </div>

            {intakeResponse?.interpreter?.summary && (
              <p className="voice-llm-summary">
                <strong>Incident Note:</strong> {intakeResponse.interpreter.summary}
              </p>
            )}

            {intakeResponse?.interpreter?.note && (
              <p className="muted-sm voice-llm-note">
                <strong>Interpreter Note:</strong> {intakeResponse.interpreter.note}
              </p>
            )}

            {extraction ? (
              <div className="voice-extraction-body">
                <dl className="compact-facts">
                  <div>
                    <dt>Village / Location</dt>
                    <dd>
                      {extraction.village} ({extraction.village_id})
                    </dd>
                  </div>
                  <div>
                    <dt>Emergency Category</dt>
                    <dd>{formatCondition(extraction.emergency_type)}</dd>
                  </div>
                  <div>
                    <dt>Severity</dt>
                    <dd>
                      <span className={`badge sev-${extraction.severity.toLowerCase()}`}>
                        {extraction.severity}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>People Affected</dt>
                    <dd>
                      {extraction.people_affected !== null ? extraction.people_affected : "Unknown"}
                    </dd>
                  </div>
                  <div>
                    <dt>Medical / Environmental Risks</dt>
                    <dd>
                      {extraction.medical_or_environmental_risks.length > 0
                        ? extraction.medical_or_environmental_risks.join("; ")
                        : "None explicitly mentioned"}
                    </dd>
                  </div>
                  <div>
                    <dt>Road / Weather Concerns</dt>
                    <dd>
                      {extraction.road_or_weather_concerns.length > 0
                        ? extraction.road_or_weather_concerns.join("; ")
                        : "None explicitly mentioned"}
                    </dd>
                  </div>
                </dl>

                <div className="voice-missing-row">
                  <strong>Missing Information:</strong>{" "}
                  {extraction.missing_info.length > 0 ? (
                    extraction.missing_info.map((item) => (
                      <span key={item} className="badge sev-medium">
                        {item}
                      </span>
                    ))
                  ) : (
                    <span className="text-ok">None flagged</span>
                  )}
                </div>
              </div>
            ) : (
              <p className="muted">
                Extracted village, category, severity, people affected, risks, and missing fields
                will appear here after the call is processed.
              </p>
            )}
          </section>

          {/* LIVE TRIAGE PIPELINE */}
          <section className="panel" aria-label="Live Triage Pipeline">
            <div className="panel-header">
              <div>
                <h2>Live Triage Pipeline</h2>
                <p className="panel-subtitle">
                  Each stage updates strictly from actual capture, translation, and backend results.
                </p>
              </div>
            </div>

            <ol className="voice-pipeline-list">
              {pipelineStages.map((stage) => (
                <li key={stage.step} className={`pipeline-step status-${stage.status}`}>
                  <span className="pipeline-num">{stage.step}</span>
                  <span className="pipeline-label">{stage.label}</span>
                  <span className={`pipeline-badge badge-stage-${stage.status}`}>
                    {formatStageStatus(stage.status)}
                  </span>
                </li>
              ))}
            </ol>
          </section>

          {/* EMERGENCY RESPONSE PANEL */}
          <section className="panel" aria-label="Emergency Response Panel">
            <div className="panel-header">
              <div>
                <h2>Emergency Response Panel</h2>
                <p className="panel-subtitle">
                  Recommendations are never treated as confirmed dispatches; restricted actions
                  require human supervisor approval.
                </p>
              </div>
            </div>

            {intakeResponse && extraction && recommendedResource && cedarDecision ? (
              <div className="voice-response-body">
                <dl className="compact-facts">
                  <div>
                    <dt>Incident ID</dt>
                    <dd className="mono-sm">{intakeResponse.incident_id}</dd>
                  </div>
                  <div>
                    <dt>Village</dt>
                    <dd>{extraction.village}</dd>
                  </div>
                  <div>
                    <dt>Emergency Type</dt>
                    <dd>{formatCondition(extraction.emergency_type)}</dd>
                  </div>
                  <div>
                    <dt>Severity</dt>
                    <dd>
                      <span className={`badge sev-${extraction.severity.toLowerCase()}`}>
                        {extraction.severity}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>People Affected</dt>
                    <dd>
                      {extraction.people_affected !== null ? extraction.people_affected : "Unknown"}
                    </dd>
                  </div>
                  <div>
                    <dt>Priority Rank</dt>
                    <dd className="mono-sm">#{intakeResponse.priority_rank}</dd>
                  </div>
                  <div>
                    <dt>Recommended Resource</dt>
                    <dd className="mono-sm">
                      {recommendedResource.kind}
                      {recommendedResource.candidate_id
                        ? ` (${recommendedResource.candidate_id})`
                        : ""}
                    </dd>
                  </div>
                  <div>
                    <dt>Resource Availability</dt>
                    <dd>
                      {recommendedResource.available_count} / {recommendedResource.total_count}{" "}
                      available (recommendation only)
                    </dd>
                  </div>
                  <div>
                    <dt>Cedar Decision</dt>
                    <dd>
                      <span
                        className={`cedar-badge ${
                          cedarDecision.status === "ALLOW"
                            ? "cedar-allow"
                            : cedarDecision.status === "DENY"
                              ? "cedar-deny"
                              : "cedar-escalated"
                        }`}
                      >
                        {cedarDecision.status}
                        {cedarDecision.policy_id ? ` (${cedarDecision.policy_id})` : ""}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>Supervisor Approval Status</dt>
                    <dd>{formatSupervisorStatus(intakeResponse.supervisor_approval_status)}</dd>
                  </div>
                </dl>

                {intakeResponse.route_constraints.length > 0 && (
                  <div className="voice-constraints-box">
                    <strong>Route Constraints:</strong>
                    <ul>
                      {intakeResponse.route_constraints.map((c) => (
                        <li key={c}>{c}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {cedarDecision.reason && (
                  <p className="muted-sm">
                    <strong>Policy / Escalation Detail:</strong> {cedarDecision.reason}
                  </p>
                )}

                <div className="voice-response-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => onViewIncidentInControlRoom(intakeResponse.incident_id)}
                  >
                    VIEW INCIDENT IN CONTROL ROOM
                  </button>
                </div>
              </div>
            ) : (
              <p className="muted">
                After processing a distress call or typed fallback message, the created incident ID,
                priority rank, recommended resource, route constraints, Cedar authorization result,
                and supervisor approval status will appear here.
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};
