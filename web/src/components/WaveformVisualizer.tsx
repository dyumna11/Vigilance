import React, { useEffect, useRef, useState } from "react";

interface WaveformVisualizerProps {
  active: boolean;
  stream: MediaStream | null;
}

const BAR_COUNT = 18;
const IDLE_BARS = new Array<number>(BAR_COUNT).fill(14);

export const WaveformVisualizer: React.FC<WaveformVisualizerProps> = ({ active, stream }) => {
  const [levels, setLevels] = useState<number[]>(IDLE_BARS);
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    if (!active || !stream || typeof window === "undefined") {
      setLevels(IDLE_BARS);
      return;
    }

    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;

    if (!AudioCtx) {
      return;
    }

    let audioCtx: AudioContext | null = null;
    let source: MediaStreamAudioSourceNode | null = null;
    let analyser: AnalyserNode | null = null;
    let cancelled = false;

    try {
      audioCtx = new AudioCtx();
      source = audioCtx.createMediaStreamSource(stream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 64;
      analyser.smoothingTimeConstant = 0.72;
      source.connect(analyser);

      const dataArray = new Uint8Array(analyser.frequencyBinCount);

      const tick = () => {
        if (cancelled || !analyser) return;
        analyser.getByteFrequencyData(dataArray);
        const next: number[] = [];
        for (let i = 0; i < BAR_COUNT; i += 1) {
          const bin = dataArray[i % dataArray.length] ?? 0;
          const pct = Math.max(12, Math.min(100, Math.round((bin / 255) * 100)));
          next.push(pct);
        }
        setLevels(next);
        rafRef.current = window.requestAnimationFrame(tick);
      };

      rafRef.current = window.requestAnimationFrame(tick);
    } catch {
      // Fallback to CSS pulse bars if Web Audio API is unavailable
    }

    return () => {
      cancelled = true;
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      try {
        source?.disconnect();
        analyser?.disconnect();
        if (audioCtx && audioCtx.state !== "closed") {
          void audioCtx.close();
        }
      } catch {
        // Ignore AudioContext cleanup errors
      }
    };
  }, [active, stream]);

  return (
    <div
      className={`waveform ${active ? "waveform-active" : ""}`}
      aria-label={active ? "Live microphone audio level" : "Microphone idle"}
      role="img"
    >
      {levels.map((height, idx) => (
        <span
          key={idx}
          className="waveform-bar"
          style={{
            height: `${active ? height : 14}%`,
            animationDelay: `${idx * 45}ms`,
          }}
        />
      ))}
    </div>
  );
};
