import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchLlmStatus,
  submitVoiceIntake,
  transcribeAudio,
  verifyVoiceIncident,
} from "../api/client";
import { WaveformVisualizer } from "../components/WaveformVisualizer";
import {
  createBrowserAudioRecorderAdapter,
  type AudioRecorderAdapter,
  type RecordedAudioClip,
} from "../services/audioRecorder";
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
  InterpreterSummary,
  LanguageDetectionResult,
  LlmStatusResponse,
  PipelineStage,
  PipelineStageStatus,
  TranscribeResponse,
  TranslationResult,
  Village,
  VoiceExtractionResult,
  VoiceIntakeResponse,
  VoiceLanguageOption,
} from "../types";

export type CallState =
  | "ready"
  | "requesting_permission"
  | "listening"
  | "uploading"
  | "transcribing"
  | "translating"
  | "awaiting_verification"
  | "processing"
  | "ended"
  | "error";

export type MicPermissionState = "not_requested" | "granted" | "denied" | "unavailable";
export type CaptureEngineMode = "whisper" | "web_speech";

interface CallForHelpPageProps {
  villages: Village[];
  onVoiceIncidentCreated: (response: VoiceIntakeResponse) => void;
  onViewIncidentInControlRoom: (incidentId: string) => void;
  speechAdapterFactory?: () => SpeechRecognitionAdapter;
  audioRecorderFactory?: () => AudioRecorderAdapter;
  translationServiceFactory?: () => TranslationServiceAdapter;
  transcribeFn?: typeof transcribeAudio;
}

const CALL_STATE_LABELS: Record<CallState, string> = {
  ready: "Ready to connect",
  requesting_permission: "Requesting microphone permission",
  listening: "Recording audio",
  uploading: "Uploading recorded audio",
  transcribing: "Whisper transcription in progress",
  translating: "Ollama translation & extraction",
  awaiting_verification: "Awaiting caller confirmation",
  processing: "Submitting to Vigilance triage",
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
  speechAdapterFactory,
  audioRecorderFactory = createBrowserAudioRecorderAdapter,
  translationServiceFactory = createBackendTranslationService,
  transcribeFn = transcribeAudio,
}) => {
  const speechAdapterRef = useRef<SpeechRecognitionAdapter | null>(null);
  if (!speechAdapterRef.current) {
    speechAdapterRef.current = (speechAdapterFactory ?? createBrowserSpeechRecognitionAdapter)();
  }
  const audioRecorderRef = useRef<AudioRecorderAdapter | null>(null);
  if (!audioRecorderRef.current) {
    audioRecorderRef.current = audioRecorderFactory();
  }
  const translationServiceRef = useRef<TranslationServiceAdapter | null>(null);
  if (!translationServiceRef.current) {
    translationServiceRef.current = translationServiceFactory();
  }

  const supportInfo = useMemo(() => getBrowserSpeechSupport(), []);
  const recorderSupported = useMemo(
    () => audioRecorderRef.current?.isSupported() ?? false,
    []
  );
  const sortedVillages = useMemo(
    () => [...villages].sort((a, b) => a.name.localeCompare(b.name)),
    [villages]
  );

  // Default to local backend Whisper (MediaRecorder) when supported, unless an explicit
  // Web Speech test adapter was injected without MediaRecorder.
  const [captureEngine, setCaptureEngine] = useState<CaptureEngineMode>(() => {
    if (audioRecorderRef.current?.isSupported()) return "whisper";
    return "web_speech";
  });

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
  const [captureMethod, setCaptureMethod] = useState<string>("microphone_whisper");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [finalTranscript, setFinalTranscript] = useState<string>("");
  const [interimTranscript, setInterimTranscript] = useState<string>("");
  const [sttConfidence, setSttConfidence] = useState<number | null>(null);
  const [whisperMeta, setWhisperMeta] = useState<TranscribeResponse | null>(null);
  const [lastAudioClip, setLastAudioClip] = useState<RecordedAudioClip | null>(null);

  const [languageDetection, setLanguageDetection] = useState<LanguageDetectionResult | null>(null);
  const [translationResult, setTranslationResult] = useState<TranslationResult | null>(null);
  const [previewExtraction, setPreviewExtraction] = useState<VoiceExtractionResult | null>(null);
  const [previewInterpreter, setPreviewInterpreter] = useState<InterpreterSummary | null>(null);
  const [isTranslating, setIsTranslating] = useState<boolean>(false);

  const [pipelineStages, setPipelineStages] = useState<PipelineStage[]>(makeInitialStages);
  const [intakeResponse, setIntakeResponse] = useState<VoiceIntakeResponse | null>(null);
  const [isSubmittingIntake, setIsSubmittingIntake] = useState<boolean>(false);
  const [callerVerified, setCallerVerified] = useState<boolean>(false);
  const [isVerifyingIncident, setIsVerifyingIncident] = useState<boolean>(false);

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
    audioRecorderRef.current?.abort();
    stopMediaTracks();
  }, [stopMediaTracks, stopTimer]);

  // Load safe backend status for Ollama, Gemini, and Whisper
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
      audioRecorderRef.current?.abort();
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

      const result = await translationServiceRef.current!.translate(cleaned, lang, {
        villageHint: villageHint || null,
        provider: interpreterProvider,
        model: interpreterProvider === "ollama" && interpreterModel ? interpreterModel : null,
      });
      setLanguageDetection(result.language_detection);
      setTranslationResult(result.translation);
      if (result.extraction) setPreviewExtraction(result.extraction);
      if (result.interpreter) setPreviewInterpreter(result.interpreter);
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
    [interpreterModel, interpreterProvider, setStageStatus, villageHint]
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
      verifiedByCaller?: boolean;
      whisperLang?: string | null;
      whisperConf?: number | null;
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
          whisper_language: options.whisperLang ?? null,
          whisper_confidence: options.whisperConf ?? null,
          call_duration_sec: options.elapsedSec,
          call_started_at: options.startedAtIso ?? new Date().toISOString(),
          location_consent: locationConsent,
          caller_verified: Boolean(options.verifiedByCaller),
          village_hint: villageHint || null,
          interpreter_provider: interpreterProvider,
          interpreter_model:
            interpreterProvider === "ollama" && interpreterModel ? interpreterModel : null,
        });

        setLanguageDetection(resp.language_detection);
        setTranslationResult(resp.translation);
        setPreviewExtraction(resp.extraction);
        setPreviewInterpreter(resp.interpreter ?? null);
        setIntakeResponse(resp);
        setCallerVerified(Boolean(options.verifiedByCaller));

        const honestStages = resp.pipeline_stages.map((st) => {
          if (!isMicrophone && st.step === 1) {
            return {
              ...st,
              label: "Voice captured (skipped — typed fallback)",
              status: "waiting" as const,
            };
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

  const resetSession = useCallback((nextCaptureMethod = "microphone_whisper") => {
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
    setWhisperMeta(null);
    setLastAudioClip(null);
    setLanguageDetection(null);
    setTranslationResult(null);
    setPreviewExtraction(null);
    setPreviewInterpreter(null);
    setIntakeResponse(null);
    setCallerVerified(false);
    setPipelineStages(makeInitialStages());
    return newSid;
  }, []);

  const processRecordedClipWithWhisper = useCallback(
    async (clip: RecordedAudioClip) => {
      setErrorMessage(null);
      if (clip.sizeBytes === 0) {
        setErrorMessage("Recorded audio is empty (0 bytes). Please check your microphone and retry.");
        setStageStatus(2, "failed");
        setCallState("error");
        return;
      }

      setCallState("uploading");
      setStageStatus(2, "processing");

      let txResp: TranscribeResponse;
      try {
        setCallState("transcribing");
        txResp = await transcribeFn(clip.blob, {
          filename: clip.filename,
          selectedLanguage,
        });
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : "Whisper transcription failed on the backend.";
        setErrorMessage(
          `${msg} You can retry Whisper transcription, switch to Browser Web Speech fallback, or use the Typed Fallback below.`
        );
        setStageStatus(2, "failed");
        setCallState("error");
        return;
      }

      setWhisperMeta(txResp);

      if (txResp.status === "no_speech" || !txResp.transcript.trim()) {
        setErrorMessage(
          txResp.note ||
            "No intelligible speech detected (silence or very low audio). Speak clearly and retry."
        );
        setStageStatus(2, "failed");
        setCallState("error");
        return;
      }

      // Preserve verbatim Whisper transcript
      const verbatim = txResp.transcript.trim();
      setFinalTranscript(verbatim);
      finalTranscriptRef.current = verbatim;
      setInterimTranscript("");
      interimTranscriptRef.current = "";
      setSttConfidence(txResp.confidence);
      setStageStatus(2, "completed");

      // Step 3 & 4: Ollama translation + structured field extraction (no dispatch yet!)
      setCallState("translating");
      setStageStatus(3, "processing");
      setStageStatus(4, "processing");
      setStageStatus(5, "processing");

      try {
        const translated = await translationServiceRef.current!.translate(
          verbatim,
          selectedLanguage,
          {
            villageHint: villageHint || null,
            provider: interpreterProvider,
            model: interpreterProvider === "ollama" && interpreterModel ? interpreterModel : null,
          }
        );

        setLanguageDetection(translated.language_detection);
        setTranslationResult(translated.translation);
        setPreviewExtraction(translated.extraction ?? null);
        setPreviewInterpreter(translated.interpreter ?? null);

        setStageStatus(3, translated.language_detection.uncertain ? "escalated" : "completed");
        setStageStatus(
          4,
          translated.translation.status === "translated" ||
            translated.translation.status === "not_needed" ||
            translated.translation.status === "partial"
            ? "completed"
            : "failed"
        );
        setStageStatus(5, "completed");

        if (translated.extraction?.village && translated.extraction.village !== "Unknown") {
          setVillageHint((prev) => prev || translated.extraction!.village);
        }

        // Pause at Human Verification before submitting to triage/dispatch
        setCallState("awaiting_verification");
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : "Failed to translate transcript via Ollama.";
        setErrorMessage(`${msg} Original Whisper transcript is preserved above — retry or verify manually.`);
        setStageStatus(4, "failed");
        setCallState("error");
      }
    },
    [
      interpreterModel,
      interpreterProvider,
      selectedLanguage,
      setStageStatus,
      transcribeFn,
      villageHint,
    ]
  );

  const handleStartCall = async () => {
    if (
      callState === "requesting_permission" ||
      callState === "listening" ||
      callState === "uploading" ||
      callState === "transcribing" ||
      callState === "translating"
    ) {
      return;
    }

    const useWhisper = captureEngine === "whisper" && recorderSupported;
    const methodLabel = useWhisper ? "microphone_whisper" : "microphone_web_speech";
    const newSid = resetSession(methodLabel);
    userEndedRef.current = false;
    setCallState("requesting_permission");

    if (!useWhisper) {
      const adapter = speechAdapterRef.current!;
      if (!adapter.isSupported()) {
        setMicPermission("unavailable");
        setErrorMessage(
          "Neither MediaRecorder nor Web Speech API is available in this browser. Use the clearly labeled Typed Fallback panel below."
        );
        setStageStatus(1, "failed");
        setCallState("error");
        return;
      }
    }

    // Request microphone permission ONLY on explicit user click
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
    } else if (useWhisper) {
      setMicPermission("unavailable");
      setErrorMessage(
        "Microphone capture (navigator.mediaDevices.getUserMedia) is unavailable here. Use the Typed Fallback below."
      );
      setStageStatus(1, "failed");
      setCallState("error");
      return;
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

    if (useWhisper) {
      try {
        const stream = mediaStreamRef.current;
        if (!stream) {
          throw new Error("Microphone stream unavailable for MediaRecorder.");
        }
        audioRecorderRef.current!.start(stream, (recErr) => {
          setErrorMessage(recErr);
          setStageStatus(1, "failed");
          stopTimer();
          stopMediaTracks();
          setCallState("error");
        });
        setCallState("listening");
      } catch (err) {
        stopTimer();
        stopMediaTracks();
        setErrorMessage(
          err instanceof Error ? err.message : "Failed to start MediaRecorder."
        );
        setStageStatus(1, "failed");
        setCallState("error");
      }
      return;
    }

    // Fallback: Browser Web Speech API
    speechAdapterRef.current!.start(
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
    const elapsed = callStartedMsRef.current
      ? Math.max(1, Math.round((Date.now() - callStartedMsRef.current) / 1000))
      : durationSec;

    if (captureMethod === "microphone_whisper" && captureEngine === "whisper") {
      userEndedRef.current = true;
      stopTimer();
      setDurationSec(elapsed);

      try {
        const clip = await audioRecorderRef.current!.stop();
        stopMediaTracks();
        setLastAudioClip(clip);
        await processRecordedClipWithWhisper(clip);
      } catch (err) {
        stopMediaTracks();
        setErrorMessage(
          err instanceof Error ? err.message : "Could not finalize audio recording."
        );
        setStageStatus(2, "failed");
        setCallState("error");
      }
      return;
    }

    // Web Speech API stop path
    const captured = [finalTranscriptRef.current, interimTranscriptRef.current]
      .filter(Boolean)
      .join(" ")
      .trim();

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

  const handleConfirmAndSubmitWhisperIntake = async () => {
    if (!finalTranscript.trim()) return;
    await runBackendIntake({
      transcript: finalTranscript.trim(),
      method: captureMethod,
      sid: sessionId,
      startedAtIso: callStartedAt,
      elapsedSec: durationSec,
      englishTranslation: translationResult?.english_translation ?? null,
      verifiedByCaller: true,
      whisperLang: whisperMeta?.whisper_language ?? null,
      whisperConf: whisperMeta?.confidence ?? null,
    });
  };

  const handleVerifyExistingIncident = async () => {
    if (!intakeResponse) return;
    setIsVerifyingIncident(true);
    try {
      const res = await verifyVoiceIncident({
        incident_id: intakeResponse.incident_id,
        confirmed_village: villageHint || null,
        location_consent: locationConsent,
      });
      setCallerVerified(res.verified);
      setIntakeResponse((prev) => (prev ? { ...prev, incident: res.incident } : prev));
      onVoiceIncidentCreated({
        ...intakeResponse,
        incident: res.incident,
      });
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to verify extracted incident details."
      );
    } finally {
      setIsVerifyingIncident(false);
    }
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
  const isBusyStage =
    callState === "uploading" ||
    callState === "transcribing" ||
    callState === "translating" ||
    isSubmittingIntake;

  const activeExtraction = intakeResponse?.extraction ?? previewExtraction;
  const activeInterpreter = intakeResponse?.interpreter ?? previewInterpreter;
  const cedarDecision = intakeResponse?.cedar_decision ?? null;
  const recommendedResource = intakeResponse?.recommended_resource ?? null;

  // 5-Stage High-Level Whisper Pipeline Summary
  const stageRecordingStatus: PipelineStageStatus =
    callState === "listening" || callState === "requesting_permission"
      ? "processing"
      : pipelineStages[0].status;
  const stageWhisperStatus: PipelineStageStatus =
    callState === "uploading" || callState === "transcribing"
      ? "processing"
      : pipelineStages[1].status;
  const stageTranslationStatus: PipelineStageStatus =
    callState === "translating" || isTranslating
      ? "processing"
      : pipelineStages[3].status;
  const stageExtractionStatus: PipelineStageStatus =
    activeExtraction !== null
      ? "completed"
      : callState === "translating"
        ? "processing"
        : pipelineStages[4].status;
  const stageVerificationStatus: PipelineStageStatus = callerVerified
    ? "completed"
    : callState === "awaiting_verification" || (intakeResponse !== null && !callerVerified)
      ? "escalated"
      : "waiting";

  const highLevelStages: Array<{ label: string; status: PipelineStageStatus }> = [
    { label: "1. Recording", status: stageRecordingStatus },
    { label: "2. Whisper transcription", status: stageWhisperStatus },
    { label: "3. Translation", status: stageTranslationStatus },
    { label: "4. Incident extraction", status: stageExtractionStatus },
    { label: "5. Human verification", status: stageVerificationStatus },
  ];

  const stateDisplayLabel =
    callState === "listening" && captureEngine === "web_speech"
      ? "Listening"
      : CALL_STATE_LABELS[callState];

  return (
    <div className="page-stack voice-page" aria-label="Call for Help Page">
      <div className="voice-proto-notice" role="note">
        <strong>LOCAL BROWSER VOICE PROTOTYPE:</strong> This page captures audio locally in your
        browser and transcribes it using local <code>faster-whisper</code> + Ollama on the backend.
        It is <strong>not</strong> connected to a real telephone number or emergency dispatch
        service.
      </div>

      {/* Clear 5-stage progress tracker */}
      <section className="panel whisper-stepper-panel" aria-label="Voice Processing Progress">
        <div className="whisper-stepper">
          {highLevelStages.map((st) => (
            <div key={st.label} className={`whisper-step status-${st.status}`}>
              <span className="whisper-step-label">{st.label}</span>
              <span className={`pipeline-badge badge-stage-${st.status}`}>
                {formatStageStatus(st.status)}
              </span>
            </div>
          ))}
        </div>
      </section>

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
              Speak in Hindi, English, or Hinglish. Vigilance transcribes locally with Whisper and
              translates via Ollama before human verification.
            </p>
          </div>

          <div className="voice-controls-grid">
            <label className="voice-field">
              <span>Speech Recognition Engine</span>
              <select
                aria-label="Speech Recognition Engine"
                className="select-sm"
                value={captureEngine}
                onChange={(e) => setCaptureEngine(e.target.value as CaptureEngineMode)}
                disabled={isCallActive || isBusyStage}
              >
                <option value="whisper" disabled={!recorderSupported}>
                  Local Whisper (MediaRecorder → faster-whisper)
                  {!recorderSupported ? " — MediaRecorder unavailable" : ""}
                </option>
                <option value="web_speech" disabled={!supportInfo.supported}>
                  Browser Web Speech API (Fallback)
                  {!supportInfo.supported ? " — unavailable" : ""}
                </option>
              </select>
            </label>

            <label className="voice-field">
              <span>Selected Language</span>
              <select
                aria-label="Selected Language"
                className="select-sm"
                value={selectedLanguage}
                onChange={(e) => setSelectedLanguage(e.target.value as VoiceLanguageOption)}
                disabled={isCallActive || isBusyStage}
              >
                <option value="auto">Auto-detect (Hindi / English / Hinglish)</option>
                <option value="hi">Hindi (हिन्दी)</option>
                <option value="en">English</option>
                <option value="hinglish">Hinglish (Mixed Hindi-English)</option>
              </select>
            </label>

            <label className="voice-field">
              <span>District Village (Optional Hint / Confirmation)</span>
              <select
                aria-label="District Village Hint"
                className="select-sm"
                value={villageHint}
                onChange={(e) => setVillageHint(e.target.value)}
                disabled={isCallActive || isBusyStage}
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
              <span>Translation & Extraction Model (Backend Only)</span>
              <select
                aria-label="AI Interpreter Provider"
                className="select-sm"
                value={interpreterProvider}
                onChange={(e) => setInterpreterProvider(e.target.value as InterpreterProvider)}
                disabled={isCallActive || isBusyStage}
              >
                <option value="auto">
                  Auto (Ollama Primary → Gemini → Local Lexicon Fallback)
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
                <option value="local">Local Deterministic Lexicon (Fallback Only)</option>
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
                  disabled={isCallActive || isBusyStage}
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
              </p>
            )}
          </div>

          <label className="voice-consent-row">
            <input
              type="checkbox"
              checked={locationConsent}
              onChange={(e) => setLocationConsent(e.target.checked)}
              disabled={isCallActive || isBusyStage}
            />
            <span>
              Caller consents to sharing location with Vigilance (required by Cedar policy for
              non-CRITICAL incidents)
            </span>
          </label>

          {captureEngine === "web_speech" && languageHintInfo.caveat && (
            <p className="voice-caveat" role="note">
              <strong>Web Speech Fallback note:</strong> {languageHintInfo.caveat}
            </p>
          )}

          {/* Central Call / Record Action */}
          <div className="voice-cta-wrap">
            <button
              type="button"
              className={`voice-call-btn state-${callState}`}
              onClick={() => void handleStartCall()}
              disabled={isCallActive || isBusyStage}
              aria-label="CALL FOR HELP"
            >
              <PhoneIcon />
              <span>
                {callState === "requesting_permission"
                  ? "CONNECTING..."
                  : callState === "listening"
                    ? "RECORDING..."
                    : callState === "uploading"
                      ? "UPLOADING..."
                      : callState === "transcribing"
                        ? "TRANSCRIBING..."
                        : callState === "translating"
                          ? "TRANSLATING..."
                          : callState === "processing"
                            ? "SUBMITTING..."
                            : "CALL FOR HELP"}
              </span>
            </button>

            <WaveformVisualizer active={callState === "listening"} stream={mediaStream} />

            <div className="voice-status-row" aria-live="polite">
              <span className={`voice-state-pill state-${callState}`} data-testid="call-state-badge">
                <span className="voice-state-dot" aria-hidden="true" />
                {stateDisplayLabel}
              </span>
              <span className="mono-sm voice-timer" aria-label="Call duration">
                {formatDuration(durationSec)}
              </span>
            </div>

            {isCallActive && (
              <div className="voice-rec-indicator" role="status">
                <span className="rec-dot" aria-hidden="true" />
                {captureEngine === "whisper"
                  ? "Recording audio (WebM/Opus) — microphone is ON"
                  : "Listening via Web Speech API — microphone is ON"}
              </div>
            )}

            {(callState === "uploading" ||
              callState === "transcribing" ||
              callState === "translating") && (
              <div className="voice-progress-note" role="status">
                {callState === "uploading" && "Uploading recorded audio to POST /transcribe..."}
                {callState === "transcribing" &&
                  "Running local faster-whisper speech recognition..."}
                {callState === "translating" &&
                  "Translating to English and extracting fields via Ollama..."}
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
                    : isBusyStage
                      ? "Processing on local backend"
                      : callState === "awaiting_verification"
                        ? "Awaiting caller confirmation"
                        : callState === "error"
                          ? "Error / Retry available"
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
                {captureEngine === "whisper" && recorderSupported
                  ? `Local faster-whisper (${llmStatus?.whisper?.model_size ?? "small"})`
                  : supportInfo.supported
                    ? `Web Speech API (${supportInfo.apiName})`
                    : "Unavailable in browser"}
              </dd>
            </div>
          </dl>

          {errorMessage && (
            <div className="voice-error-box" role="alert">
              <div>
                <strong>Voice Intake Notice:</strong> {errorMessage}
              </div>
              <div className="voice-retry-row">
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={() => void handleStartCall()}
                  disabled={isCallActive || isBusyStage}
                >
                  Retry Recording
                </button>
                {lastAudioClip && lastAudioClip.sizeBytes > 0 && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-xs"
                    onClick={() => void processRecordedClipWithWhisper(lastAudioClip)}
                    disabled={isCallActive || isBusyStage}
                  >
                    Retry Transcription
                  </button>
                )}
                {captureEngine === "whisper" && supportInfo.supported && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-xs"
                    onClick={() => {
                      setCaptureEngine("web_speech");
                      setErrorMessage(null);
                      setCallState("ready");
                    }}
                  >
                    Switch to Web Speech Fallback
                  </button>
                )}
              </div>
            </div>
          )}

          <div className="voice-privacy-bar">
            <MicPrivacyIcon />
            <span>
              <strong>Microphone Privacy:</strong> Permission is requested only when you press CALL
              FOR HELP. Audio is sent only to your local backend <code>POST /transcribe</code>{" "}
              endpoint when you end the call. Capture stops immediately when you press End Call.
            </span>
          </div>

          <details className="voice-compat-details">
            <summary>Local Whisper & Browser Compatibility Notes</summary>
            <p className="muted-sm">
              Primary capture uses <code>MediaRecorder</code> (WebM/Opus / OGG / MP4) uploaded to
              local <code>faster-whisper</code> on the backend.
            </p>
            <p className="muted-sm">{supportInfo.limitationNote}</p>
          </details>

          {/* Clearly labeled typed fallback (never claims text was spoken) */}
          <section className="voice-fallback-box" aria-label="Typed Fallback Input">
            <div className="voice-fallback-head">
              <h3>Typed Fallback Test Input</h3>
              <span className="pill">NOT recorded from microphone</span>
            </div>
            <p className="muted-sm">
              Use this only when a microphone is unavailable to test Ollama translation, extraction,
              triage, and Cedar policies.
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
              disabled={!typedDraft.trim() || isBusyStage || isCallActive}
            >
              {isSubmittingIntake ? "Processing via Backend..." : "Process Typed Message"}
            </button>
          </section>
        </section>

        {/* RIGHT COLUMN — TRANSCRIPTION, TRANSLATION, EXTRACTION, VERIFICATION & RESPONSE */}
        <div className="voice-right-col">
          {/* LIVE CALL TRANSCRIPTION */}
          <section className="panel" aria-label="LIVE CALL TRANSCRIPTION">
            <div className="panel-header">
              <div>
                <h2>LIVE CALL TRANSCRIPTION</h2>
                <p className="panel-subtitle">
                  Original Whisper/STT transcript and Ollama English translation are preserved
                  separately.
                </p>
              </div>
              {captureMethod === "typed_fallback_not_microphone" && combinedOriginalTranscript && (
                <span className="badge sev-medium">Typed fallback (not spoken)</span>
              )}
              {(callState === "transcribing" || isTranslating || callState === "translating") && (
                <span className="badge sev-high">
                  {callState === "transcribing" ? "Whisper Transcribing..." : "Translating..."}
                </span>
              )}
            </div>

            <div className="voice-transcript-grid">
              <div className="voice-transcript-box" aria-label="Original Speech">
                <div className="voice-box-header">
                  <span className="section-eyebrow">Original Speech Transcript</span>
                  {sttConfidence !== null && (
                    <span className="mono-sm muted">
                      Confidence: {Math.round(sttConfidence * 100)}%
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
                      ? captureEngine === "whisper"
                        ? "Recording audio... Whisper transcript will appear here when you press End Call."
                        : "Listening for speech... words will appear here verbatim."
                      : callState === "transcribing"
                        ? "Running faster-whisper on recorded audio..."
                        : "Waiting for caller speech. No fake transcription is generated."}
                  </p>
                )}
                {whisperMeta?.note && (
                  <small className="muted-sm">{whisperMeta.note}</small>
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
                      "Ollama English translation appears here once speech is transcribed."}
                  </p>
                )}
                {translationResult?.note && translationResult.english_translation && (
                  <small className="muted-sm">{translationResult.note}</small>
                )}
              </div>
            </div>

            <dl className="voice-info-strip">
              <div>
                <dt>Detected Language</dt>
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
                  ) : whisperMeta ? (
                    <span>
                      {formatLanguageLabel(whisperMeta.whisper_language)} (
                      {Math.round(whisperMeta.language_probability * 100)}%)
                    </span>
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
                <dd>{stateDisplayLabel}</dd>
              </div>
            </dl>
          </section>

          {/* AI INCIDENT UNDERSTANDING & HUMAN VERIFICATION */}
          <section className="panel" aria-label="AI Incident Understanding">
            <div className="panel-header">
              <div>
                <h2>Extracted Emergency Details</h2>
                <p className="panel-subtitle">
                  Conservative extraction — uncertain or omitted details remain Unknown until
                  confirmed.
                </p>
              </div>
              {activeInterpreter && (
                <span className="pill pill-mode" data-testid="interpreter-badge">
                  Interpreter: {activeInterpreter.provider_used.toUpperCase()}
                  {activeInterpreter.model_used ? ` (${activeInterpreter.model_used})` : ""}
                  {activeInterpreter.fallback_used ? " • fallback" : ""}
                </span>
              )}
            </div>

            {activeInterpreter?.summary && (
              <p className="voice-llm-summary">
                <strong>Incident Note:</strong> {activeInterpreter.summary}
              </p>
            )}

            {activeInterpreter?.note && (
              <p className="muted-sm voice-llm-note">
                <strong>Interpreter Note:</strong> {activeInterpreter.note}
              </p>
            )}

            {activeExtraction ? (
              <div className="voice-extraction-body">
                <dl className="compact-facts">
                  <div>
                    <dt>Village / Location</dt>
                    <dd>
                      {activeExtraction.village} ({activeExtraction.village_id})
                    </dd>
                  </div>
                  <div>
                    <dt>Emergency Category</dt>
                    <dd>{formatCondition(activeExtraction.emergency_type)}</dd>
                  </div>
                  <div>
                    <dt>Severity</dt>
                    <dd>
                      <span className={`badge sev-${activeExtraction.severity.toLowerCase()}`}>
                        {activeExtraction.severity}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>Number of People Affected</dt>
                    <dd>
                      {activeExtraction.people_affected !== null
                        ? activeExtraction.people_affected
                        : "Unknown"}
                    </dd>
                  </div>
                  <div>
                    <dt>Injuries or Immediate Risks</dt>
                    <dd>
                      {(activeExtraction.injuries_or_immediate_risks ??
                        activeExtraction.medical_or_environmental_risks).length > 0
                        ? (
                            activeExtraction.injuries_or_immediate_risks ??
                            activeExtraction.medical_or_environmental_risks
                          ).join("; ")
                        : "Unknown"}
                    </dd>
                  </div>
                  <div>
                    <dt>Requested Assistance</dt>
                    <dd>{activeExtraction.requested_assistance || "Unknown"}</dd>
                  </div>
                </dl>

                <div className="voice-missing-row">
                  <strong>Missing Information:</strong>{" "}
                  {activeExtraction.missing_info.length > 0 ? (
                    activeExtraction.missing_info.map((item) => (
                      <span key={item} className="badge sev-medium">
                        {item}
                      </span>
                    ))
                  ) : (
                    <span className="text-ok">None flagged</span>
                  )}
                </div>

                {/* Caller Confirmation / Human Verification Prompt */}
                {callState === "awaiting_verification" && !intakeResponse && (
                  <div
                    className="voice-verify-card"
                    role="region"
                    aria-label="Caller Verification Required"
                  >
                    <strong>Human Verification Required Before Triage:</strong>
                    <p className="muted-sm">
                      Transcription and translation never directly dispatch resources. Confirm the
                      extracted village/location ({villageHint || activeExtraction.village}) and
                      critical details before submitting to Vigilance triage and Cedar guardrails.
                    </p>
                    <div className="voice-verify-actions">
                      <button
                        type="button"
                        className="btn btn-approve"
                        onClick={() => void handleConfirmAndSubmitWhisperIntake()}
                        disabled={isSubmittingIntake}
                      >
                        {isSubmittingIntake
                          ? "Submitting..."
                          : "Confirm Extracted Details & Submit to Triage"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => void handleStartCall()}
                        disabled={isSubmittingIntake}
                      >
                        Retry Recording
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <p className="muted">
                Extracted village, emergency category, severity, people affected, injuries/risks,
                requested assistance, and missing fields will appear here after transcription and
                translation.
              </p>
            )}
          </section>

          {/* LIVE TRIAGE PIPELINE */}
          <section className="panel" aria-label="Live Triage Pipeline">
            <div className="panel-header">
              <div>
                <h2>Live Triage Pipeline</h2>
                <p className="panel-subtitle">
                  Each stage updates strictly from actual capture, Whisper STT, Ollama translation,
                  and Cedar backend results.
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
              {intakeResponse && (
                <span className={`badge ${callerVerified ? "sev-low" : "sev-high"}`}>
                  {callerVerified ? "Caller Verified" : "Awaiting Caller Verification"}
                </span>
              )}
            </div>

            {intakeResponse && activeExtraction && recommendedResource && cedarDecision ? (
              <div className="voice-response-body">
                <dl className="compact-facts">
                  <div>
                    <dt>Incident ID</dt>
                    <dd className="mono-sm">{intakeResponse.incident_id}</dd>
                  </div>
                  <div>
                    <dt>Village</dt>
                    <dd>{intakeResponse.incident.village || activeExtraction.village}</dd>
                  </div>
                  <div>
                    <dt>Emergency Type</dt>
                    <dd>{formatCondition(activeExtraction.emergency_type)}</dd>
                  </div>
                  <div>
                    <dt>Severity</dt>
                    <dd>
                      <span className={`badge sev-${activeExtraction.severity.toLowerCase()}`}>
                        {activeExtraction.severity}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>People Affected</dt>
                    <dd>
                      {activeExtraction.people_affected !== null
                        ? activeExtraction.people_affected
                        : "Unknown"}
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

                {!callerVerified && (
                  <div className="voice-verify-card" role="note">
                    <strong>Confirm Extracted Location & Critical Details:</strong> Please confirm
                    the village ({villageHint || intakeResponse.incident.village}) and critical
                    details before treating this voice report as verified.
                    <div className="voice-verify-actions">
                      <button
                        type="button"
                        className="btn btn-approve btn-xs"
                        onClick={() => void handleVerifyExistingIncident()}
                        disabled={isVerifyingIncident}
                      >
                        {isVerifyingIncident
                          ? "Verifying..."
                          : "Confirm Location & Critical Details"}
                      </button>
                    </div>
                  </div>
                )}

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
                After processing and verifying a distress call or typed fallback message, the
                created incident ID, priority rank, recommended resource, route constraints, Cedar
                authorization result, and supervisor approval status will appear here.
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};
