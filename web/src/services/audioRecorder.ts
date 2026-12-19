export interface RecordedAudioClip {
  blob: Blob;
  mimeType: string;
  filename: string;
  sizeBytes: number;
}

export interface AudioRecorderAdapter {
  readonly id: string;
  readonly displayName: string;
  isSupported(): boolean;
  getPreferredMimeType(): string;
  start(stream: MediaStream, onError?: (message: string) => void): void;
  stop(): Promise<RecordedAudioClip>;
  abort(): void;
}

const PREFERRED_MIME_TYPES: string[] = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/ogg",
  "audio/mp4",
];

export function pickSupportedAudioMimeType(): string {
  if (typeof MediaRecorder === "undefined") return "";
  if (typeof MediaRecorder.isTypeSupported !== "function") {
    return "audio/webm";
  }
  for (const mime of PREFERRED_MIME_TYPES) {
    try {
      if (MediaRecorder.isTypeSupported(mime)) {
        return mime;
      }
    } catch {
      // Ignore MIME check exceptions
    }
  }
  return "";
}

function extensionForMime(mimeType: string): string {
  const lower = mimeType.toLowerCase();
  if (lower.includes("ogg") || lower.includes("opus")) return "ogg";
  if (lower.includes("mp4") || lower.includes("m4a")) return "m4a";
  if (lower.includes("wav")) return "wav";
  return "webm";
}

export function createBrowserAudioRecorderAdapter(): AudioRecorderAdapter {
  let recorder: MediaRecorder | null = null;
  let chunks: BlobPart[] = [];
  let activeMimeType = "";

  return {
    id: "browser_media_recorder",
    displayName: "MediaRecorder (WebM/Opus → Backend Whisper)",

    isSupported(): boolean {
      return typeof window !== "undefined" && typeof MediaRecorder !== "undefined";
    },

    getPreferredMimeType(): string {
      return pickSupportedAudioMimeType();
    },

    start(stream: MediaStream, onError?: (message: string) => void): void {
      if (typeof MediaRecorder === "undefined") {
        throw new Error("MediaRecorder is not supported in this browser.");
      }

      if (recorder && recorder.state !== "inactive") {
        try {
          recorder.stop();
        } catch {
          // Ignore stale recorder stop errors
        }
      }

      chunks = [];
      const chosenMime = pickSupportedAudioMimeType();
      const instance = chosenMime
        ? new MediaRecorder(stream, { mimeType: chosenMime })
        : new MediaRecorder(stream);

      activeMimeType = instance.mimeType || chosenMime || "audio/webm";

      instance.ondataavailable = (ev: BlobEvent) => {
        if (ev.data && ev.data.size > 0) {
          chunks.push(ev.data);
        }
      };

      instance.onerror = () => {
        onError?.("Browser MediaRecorder encountered an audio recording error.");
      };

      recorder = instance;
      instance.start(250);
    },

    stop(): Promise<RecordedAudioClip> {
      return new Promise((resolve, reject) => {
        const current = recorder;
        if (!current) {
          reject(new Error("No active MediaRecorder session."));
          return;
        }

        const finalize = () => {
          const mime = current.mimeType || activeMimeType || "audio/webm";
          const blob = new Blob(chunks, { type: mime });
          const ext = extensionForMime(mime);
          recorder = null;
          chunks = [];
          resolve({
            blob,
            mimeType: mime,
            filename: `emergency-recording.${ext}`,
            sizeBytes: blob.size,
          });
        };

        if (current.state === "inactive") {
          finalize();
          return;
        }

        current.onstop = finalize;
        current.onerror = () => {
          recorder = null;
          reject(new Error("Failed while finalizing recorded audio."));
        };

        try {
          current.stop();
        } catch (err) {
          recorder = null;
          reject(err instanceof Error ? err : new Error("Failed to stop MediaRecorder."));
        }
      });
    },

    abort(): void {
      if (!recorder) return;
      try {
        if (recorder.state !== "inactive") {
          recorder.onstop = null;
          recorder.stop();
        }
      } catch {
        // Ignore abort cleanup errors
      }
      recorder = null;
      chunks = [];
    },
  };
}
