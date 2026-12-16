import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";

import type { SessionTurnItem } from "../../lib/types";
import { Button } from "../ui/button";
import { cn } from "../ui/utils";

export interface AudioSeekRequest {
  turnIndex: number;
  startMs: number;
  nonce: number;
}

interface SyncedWaveformPlayerProps {
  sessionId: string;
  audioTurns: SessionTurnItem[];
  seekRequest: AudioSeekRequest | null;
}

function formatTimeSec(sec: number): string {
  const safe = Math.max(0, sec);
  const mins = Math.floor(safe / 60);
  const rem = Math.floor(safe % 60);
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

export function SyncedWaveformPlayer({
  sessionId,
  audioTurns,
  seekRequest,
}: SyncedWaveformPlayerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const loadedTurnRef = useRef<number | null>(null);
  const isReadyRef = useRef(false);
  const pendingSeekSecRef = useRef<number | null>(null);

  const [selectedTurnIndex, setSelectedTurnIndex] = useState<number | null>(
    audioTurns[0]?.turn_index ?? null,
  );
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    if (audioTurns.length === 0) {
      setSelectedTurnIndex(null);
      return;
    }
    if (
      selectedTurnIndex === null ||
      !audioTurns.some((t) => t.turn_index === selectedTurnIndex)
    ) {
      setSelectedTurnIndex(audioTurns[0].turn_index);
    }
  }, [audioTurns, selectedTurnIndex]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const ws = WaveSurfer.create({
      container,
      backend: "MediaElement",
      height: 68,
      waveColor: "#D8D1C4",
      progressColor: "#C2412D",
      cursorColor: "#161615",
      cursorWidth: 2,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      normalize: true,
    });
    wsRef.current = ws;

    ws.on("ready", (dur) => {
      isReadyRef.current = true;
      setDuration(dur);
      setLoadError(null);
      if (pendingSeekSecRef.current !== null) {
        const target = pendingSeekSecRef.current;
        pendingSeekSecRef.current = null;
        ws.setTime(Math.max(0, Math.min(dur || target, target)));
        void ws.play().catch(() => {});
      }
    });
    ws.on("play", () => setIsPlaying(true));
    ws.on("pause", () => setIsPlaying(false));
    ws.on("finish", () => setIsPlaying(false));
    ws.on("timeupdate", (t) => setCurrentTime(t));
    ws.on("error", () => {
      setLoadError("Could not load turn audio.");
      setIsPlaying(false);
    });

    return () => {
      wsRef.current = null;
      loadedTurnRef.current = null;
      isReadyRef.current = false;
      ws.destroy();
    };
  }, []);

  useEffect(() => {
    const ws = wsRef.current;
    if (!ws || selectedTurnIndex === null) return;
    if (loadedTurnRef.current === selectedTurnIndex) return;

    loadedTurnRef.current = selectedTurnIndex;
    isReadyRef.current = false;
    setCurrentTime(0);
    setDuration(0);
    setIsPlaying(false);
    setLoadError(null);

    const url = `/api/audio/${sessionId}/${selectedTurnIndex}`;
    void ws.load(url).catch(() => {
      setLoadError("Could not load turn audio.");
    });
  }, [sessionId, selectedTurnIndex]);

  useEffect(() => {
    if (!seekRequest) return;
    const ws = wsRef.current;
    const targetSec = Math.max(0, seekRequest.startMs / 1000);

    if (selectedTurnIndex !== seekRequest.turnIndex) {
      pendingSeekSecRef.current = targetSec;
      setSelectedTurnIndex(seekRequest.turnIndex);
      return;
    }

    if (ws && isReadyRef.current) {
      const dur = ws.getDuration();
      ws.setTime(dur > 0 ? Math.min(dur, targetSec) : targetSec);
      void ws.play().catch(() => {});
    } else {
      pendingSeekSecRef.current = targetSec;
    }
  }, [seekRequest, selectedTurnIndex]);

  if (audioTurns.length === 0) {
    return null;
  }

  return (
    <div
      data-testid="synced-waveform-player"
      className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void wsRef.current?.playPause()}
            disabled={selectedTurnIndex === null}
          >
            {isPlaying ? "Pause Audio" : "Play Audio"}
          </Button>
          <span className="font-mono-tabular text-xs text-[var(--ink-secondary)]">
            {formatTimeSec(currentTime)} / {formatTimeSec(duration)}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {audioTurns.map((turn) => {
            const label =
              turn.phase === "warmup"
                ? `Warm-Up (T${turn.turn_index})`
                : turn.phase === "closing"
                  ? `Closing (T${turn.turn_index})`
                  : `Q${turn.question_index + 1} (T${turn.turn_index})`;
            const active = selectedTurnIndex === turn.turn_index;
            return (
              <button
                key={turn.turn_index}
                type="button"
                onClick={() => {
                  pendingSeekSecRef.current = null;
                  setSelectedTurnIndex(turn.turn_index);
                }}
                className={cn(
                  "rounded border px-2.5 py-1 font-mono-tabular text-[11px] transition-colors cursor-pointer",
                  active
                    ? "border-[var(--ink-primary)] bg-[var(--ink-primary)] text-white"
                    : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                )}
              >
                {label}
              </button>
            );
          })}
        </div>
      </div>

      <div ref={containerRef} className="mt-3 w-full overflow-hidden rounded bg-[var(--bg-canvas)] px-2 py-1" />

      {loadError ? (
        <p className="mt-2 text-xs text-[var(--signal-red)]">{loadError}</p>
      ) : (
        <p className="mt-2 text-[11px] text-[var(--ink-secondary)]">
          Click any highlighted transcript phrase below to jump straight to that moment.
        </p>
      )}
    </div>
  );
}
