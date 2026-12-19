import type { VoiceLanguageOption } from "../types";

export type SpeechEngineErrorCode =
  | "unsupported"
  | "permission_denied"
  | "no_microphone"
  | "no_speech"
  | "network"
  | "aborted"
  | "audio_capture"
  | "unknown";

export interface SpeechTranscriptEvent {
  finalTranscript: string;
  interimTranscript: string;
  combinedTranscript: string;
  providerConfidence: number | null;
}

export interface SpeechEngineError {
  code: SpeechEngineErrorCode;
  message: string;
}

export interface SpeechRecognitionCallbacks {
  onStart?: () => void;
  onResult?: (event: SpeechTranscriptEvent) => void;
  onError?: (error: SpeechEngineError) => void;
  onEnd?: () => void;
}

export interface SpeechRecognitionStartOptions {
  language: VoiceLanguageOption;
  continuous?: boolean;
  interimResults?: boolean;
}

/**
 * Replaceable speech-to-text contract.
 * Browser Web Speech API implements this today; streaming telephony/cloud engines
 * (Exotel, Plivo, Deepgram, Amazon Transcribe Streaming, Whisper server) can plug in
 * behind the same interface without redesigning the Call for Help UI.
 */
export interface SpeechRecognitionAdapter {
  readonly id: string;
  readonly displayName: string;
  isSupported(): boolean;
  start(options: SpeechRecognitionStartOptions, callbacks: SpeechRecognitionCallbacks): void;
  stop(): void;
  abort(): void;
}

export interface BrowserSpeechSupportInfo {
  supported: boolean;
  apiName: "SpeechRecognition" | "webkitSpeechRecognition" | "none";
  supportsContinuous: boolean;
  limitationNote: string;
  futureProviderPath: string;
}

interface BrowserSpeechRecognitionAlternative {
  transcript: string;
  confidence: number;
}

interface BrowserSpeechRecognitionResult {
  isFinal: boolean;
  length: number;
  [index: number]: BrowserSpeechRecognitionAlternative;
}

interface BrowserSpeechRecognitionResultList {
  length: number;
  [index: number]: BrowserSpeechRecognitionResult;
}

interface BrowserSpeechRecognitionEventLike extends Event {
  resultIndex: number;
  results: BrowserSpeechRecognitionResultList;
}

interface BrowserSpeechRecognitionErrorEventLike extends Event {
  error: string;
  message?: string;
}

interface BrowserSpeechRecognitionLike extends EventTarget {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  maxAlternatives: number;
  onstart: ((this: BrowserSpeechRecognitionLike, ev: Event) => unknown) | null;
  onresult:
    | ((this: BrowserSpeechRecognitionLike, ev: BrowserSpeechRecognitionEventLike) => unknown)
    | null;
  onerror:
    | ((this: BrowserSpeechRecognitionLike, ev: BrowserSpeechRecognitionErrorEventLike) => unknown)
    | null;
  onend: ((this: BrowserSpeechRecognitionLike, ev: Event) => unknown) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type SpeechRecognitionConstructor = new () => BrowserSpeechRecognitionLike;

declare global {
  interface Window {
    SpeechRecognition?: SpeechRecognitionConstructor;
    webkitSpeechRecognition?: SpeechRecognitionConstructor;
  }
}

function getSpeechConstructor(): {
  ctor: SpeechRecognitionConstructor | null;
  apiName: "SpeechRecognition" | "webkitSpeechRecognition" | "none";
} {
  if (typeof window === "undefined") {
    return { ctor: null, apiName: "none" };
  }
  if (window.SpeechRecognition) {
    return { ctor: window.SpeechRecognition, apiName: "SpeechRecognition" };
  }
  if (window.webkitSpeechRecognition) {
    return { ctor: window.webkitSpeechRecognition, apiName: "webkitSpeechRecognition" };
  }
  return { ctor: null, apiName: "none" };
}

export function getBrowserSpeechSupport(): BrowserSpeechSupportInfo {
  const { ctor, apiName } = getSpeechConstructor();
  if (!ctor) {
    return {
      supported: false,
      apiName: "none",
      supportsContinuous: false,
      limitationNote:
        "This browser does not expose the Web Speech API (SpeechRecognition). Live microphone recognition requires Chromium/Chrome/Edge or a backend streaming STT provider.",
      futureProviderPath:
        "Implement SpeechRecognitionAdapter backed by a server-side WebSocket streaming engine (e.g. Amazon Transcribe Streaming, Deepgram, or Exotel/Plivo telephony media streams).",
    };
  }
  return {
    supported: true,
    apiName,
    supportsContinuous: true,
    limitationNote:
      "Browser Web Speech API does not natively auto-detect code-switched Hinglish in a single session and varies by browser. Select Hindi (hi-IN) or English (en-IN) manually for best accuracy.",
    futureProviderPath:
      "Swap in a provider-backed streaming STT adapter (server-side credentials only) for consistent Hindi/English/Hinglish code-switching and telephony audio (Exotel/Plivo).",
  };
}

/**
 * Maps Vigilance's language selection to a BCP-47 hint for browser Web Speech API.
 * Note: "auto" and "hinglish" default to "en-IN" (or "hi-IN" when Hindi is chosen)
 * because browsers require a single BCP-47 tag per recognition session.
 */
export function getSpeechLanguageHint(language: VoiceLanguageOption): {
  bcp47: string;
  caveat: string | null;
} {
  switch (language) {
    case "hi":
      return {
        bcp47: "hi-IN",
        caveat: null,
      };
    case "en":
      return {
        bcp47: "en-IN",
        caveat: null,
      };
    case "hinglish":
      return {
        bcp47: "en-IN",
        caveat:
          "Browser STT cannot run true dual-script Hinglish recognition natively; using en-IN hint and preserving whatever the engine transcribes verbatim.",
      };
    case "auto":
    default:
      return {
        bcp47: "en-IN",
        caveat:
          "Browser Web Speech API requires one BCP-47 tag per session; defaulting to en-IN. Switch manually to Hindi (hi-IN) if speaking Hindi.",
      };
  }
}

function mapBrowserError(errorCode: string, message?: string): SpeechEngineError {
  switch (errorCode) {
    case "not-allowed":
    case "service-not-allowed":
      return {
        code: "permission_denied",
        message: "Microphone or speech service permission was denied by the browser.",
      };
    case "audio-capture":
      return {
        code: "audio_capture",
        message: "No working microphone was detected or audio capture failed.",
      };
    case "no-speech":
      return {
        code: "no_speech",
        message: "No speech was detected. Speak clearly near the microphone and try again.",
      };
    case "network":
      return {
        code: "network",
        message:
          "Browser speech service reported a network error. Check connectivity or use the typed fallback input.",
      };
    case "aborted":
      return {
        code: "aborted",
        message: "Speech recognition session stopped.",
      };
    default:
      return {
        code: "unknown",
        message: message || `Speech recognition error (${errorCode}).`,
      };
  }
}

export function createBrowserSpeechRecognitionAdapter(): SpeechRecognitionAdapter {
  let recognition: BrowserSpeechRecognitionLike | null = null;
  let finalChunks: string[] = [];

  return {
    id: "browser_web_speech_api",
    displayName: "Browser Web Speech API",

    isSupported(): boolean {
      return getSpeechConstructor().ctor !== null;
    },

    start(options: SpeechRecognitionStartOptions, callbacks: SpeechRecognitionCallbacks): void {
      const { ctor } = getSpeechConstructor();
      if (!ctor) {
        callbacks.onError?.({
          code: "unsupported",
          message:
            "Browser Web Speech API is unavailable here. Use Chrome/Edge for live voice or connect a backend streaming STT provider.",
        });
        return;
      }

      // Clean up any previous session before starting a new one
      if (recognition) {
        try {
          recognition.abort();
        } catch {
          // Ignore teardown errors on stale instances
        }
        recognition = null;
      }

      finalChunks = [];
      const instance = new ctor();
      instance.continuous = options.continuous ?? true;
      instance.interimResults = options.interimResults ?? true;
      instance.maxAlternatives = 1;
      instance.lang = getSpeechLanguageHint(options.language).bcp47;

      instance.onstart = () => {
        callbacks.onStart?.();
      };

      instance.onresult = (event: BrowserSpeechRecognitionEventLike) => {
        let interim = "";
        let latestConfidence: number | null = null;

        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const alt = result?.[0];
          if (!alt) continue;
          const text = alt.transcript ?? "";
          if (typeof alt.confidence === "number" && alt.confidence > 0) {
            latestConfidence = Math.round(alt.confidence * 100) / 100;
          }
          if (result.isFinal) {
            if (text.trim()) finalChunks.push(text.trim());
          } else {
            interim += text;
          }
        }

        const finalTranscript = finalChunks.join(" ").trim();
        const interimTranscript = interim.trim();
        const combinedTranscript = [finalTranscript, interimTranscript]
          .filter(Boolean)
          .join(" ")
          .trim();

        callbacks.onResult?.({
          finalTranscript,
          interimTranscript,
          combinedTranscript,
          providerConfidence: latestConfidence,
        });
      };

      instance.onerror = (event: BrowserSpeechRecognitionErrorEventLike) => {
        callbacks.onError?.(mapBrowserError(event.error, event.message));
      };

      instance.onend = () => {
        if (recognition === instance) {
          recognition = null;
        }
        callbacks.onEnd?.();
      };

      recognition = instance;
      try {
        instance.start();
      } catch (err) {
        recognition = null;
        callbacks.onError?.({
          code: "unknown",
          message: err instanceof Error ? err.message : "Failed to start speech recognition.",
        });
      }
    },

    stop(): void {
      if (!recognition) return;
      try {
        recognition.stop();
      } catch {
        // Ignore stop errors if recognition has already ended
      }
    },

    abort(): void {
      if (!recognition) return;
      try {
        recognition.abort();
      } catch {
        // Ignore abort errors
      }
      recognition = null;
    },
  };
}
