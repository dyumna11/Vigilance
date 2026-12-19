import { translateTranscript } from "../api/client";
import type {
  TranslateResponse,
  VoiceLanguageOption,
} from "../types";

/**
 * Separate, replaceable translation provider contract.
 * All external provider credentials (if configured in future) stay strictly on the backend.
 * This client never embeds API keys and never pretends untranslated text was translated.
 */
export interface TranslationServiceAdapter {
  readonly id: string;
  readonly displayName: string;
  translate(
    text: string,
    selectedLanguage: VoiceLanguageOption,
    options?: {
      villageHint?: string | null;
      provider?: string;
      model?: string | null;
    }
  ): Promise<TranslateResponse>;
}

export function createBackendTranslationService(): TranslationServiceAdapter {
  return {
    id: "backend_translate_endpoint",
    displayName: "Vigilance Backend Translator (Ollama Primary + Local Lexicon Fallback)",

    async translate(
      text: string,
      selectedLanguage: VoiceLanguageOption,
      options?: {
        villageHint?: string | null;
        provider?: string;
        model?: string | null;
      }
    ): Promise<TranslateResponse> {
      const cleaned = text.trim();
      if (!cleaned) {
        return {
          is_simulation: true,
          language_detection: {
            detected_language: "uncertain",
            confidence: 0,
            uncertain: true,
            reason: "No transcript text available yet.",
            provider: "backend_translate_endpoint",
          },
          translation: {
            original_text: text,
            english_translation: null,
            source_language: "uncertain",
            status: "unavailable",
            provider: "backend_translate_endpoint",
            note: "Waiting for speech transcript before translating.",
          },
        };
      }

      try {
        return await translateTranscript(cleaned, selectedLanguage, options);
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Translation service request failed.";
        return {
          is_simulation: true,
          language_detection: {
            detected_language: selectedLanguage === "auto" ? "uncertain" : selectedLanguage,
            confidence: 0,
            uncertain: true,
            reason: "Backend language detection unreachable; no guess generated.",
            provider: "backend_translate_endpoint",
          },
          translation: {
            original_text: cleaned,
            english_translation: null,
            source_language: selectedLanguage,
            status: "error",
            provider: "backend_translate_endpoint",
            note: `Translation failed: ${message}. Original speech is preserved verbatim.`,
          },
        };
      }
    },
  };
}
