import { cn } from "../ui/utils";
import type { VoiceState } from "../../stores/interviewStore";

interface AcousticRingProps {
  voiceState: VoiceState;
  amplitude: number;
  thinkTimeActive: boolean;
  remainingSec: number | null;
}

function formatCountdown(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function AcousticRing({
  voiceState,
  amplitude,
  thinkTimeActive,
  remainingSec,
}: AcousticRingProps) {
  const clamped = Math.max(0, Math.min(1, amplitude));
  const isSpeakingAi = voiceState === "AI_SPEAKING";
  const isListening =
    voiceState === "LISTENING_NORMAL" ||
    voiceState === "SOFT_NUDGE_30S" ||
    voiceState === "GRACE_BUFFER";
  const isWarning = voiceState === "SOFT_NUDGE_30S" || voiceState === "GRACE_BUFFER";

  const outerRadius = 74 + clamped * 22;
  const innerRadius = 56 + clamped * 8;

  const ringStroke = isSpeakingAi
    ? "#C2412D"
    : isWarning
      ? "#9A6315"
      : isListening
        ? "#161615"
        : "#9A968E";

  const haloStroke = isSpeakingAi
    ? "rgba(194, 65, 45, 0.28)"
    : isWarning
      ? "rgba(154, 99, 21, 0.28)"
      : isListening
        ? "rgba(22, 22, 21, 0.16)"
        : "rgba(229, 224, 214, 0.8)";

  const stateHeading =
    voiceState === "AI_SPEAKING"
      ? "Interviewer Speaking"
      : voiceState === "SUBMITTING_TURN"
        ? "Processing Turn"
        : voiceState === "GRACE_BUFFER"
          ? "Grace Buffer"
          : voiceState === "SOFT_NUDGE_30S"
            ? "Wrapping Up"
            : voiceState === "LISTENING_NORMAL"
              ? thinkTimeActive
                ? "Think-Time Buffer"
                : "Listening"
              : "Standby";

  return (
    <div className="flex flex-col items-center justify-center gap-3 py-4">
      <div className="relative flex h-[220px] w-[220px] items-center justify-center">
        <svg
          viewBox="0 0 220 220"
          className={cn(
            "h-full w-full transition-transform duration-150",
            isSpeakingAi && "animate-pulse",
          )}
          role="img"
          aria-label={`Acoustic ring: ${stateHeading}`}
        >
          <circle
            cx="110"
            cy="110"
            r="98"
            fill="none"
            stroke="#E5E0D6"
            strokeWidth="1"
            strokeDasharray="3 5"
          />
          <circle
            cx="110"
            cy="110"
            r={outerRadius}
            fill="none"
            stroke={haloStroke}
            strokeWidth={isListening || isSpeakingAi ? 10 : 2}
            className="transition-all duration-100"
          />
          <circle
            cx="110"
            cy="110"
            r={innerRadius}
            fill="#FFFFFF"
            stroke={ringStroke}
            strokeWidth={isListening || isSpeakingAi ? 2.5 : 1.5}
            className="transition-all duration-100"
          />
        </svg>

        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
          {remainingSec !== null ? (
            <span
              data-testid="voice-timer-display"
              className={cn(
                "font-mono-tabular text-3xl font-semibold tracking-tight",
                isWarning ? "text-[var(--signal-amber)]" : "text-[var(--ink-primary)]",
              )}
            >
              {formatCountdown(remainingSec)}
            </span>
          ) : (
            <span className="font-mono-tabular text-sm font-semibold uppercase tracking-widest text-[var(--ink-primary)]">
              {isSpeakingAi ? "TTS" : isListening ? "REC" : "IDLE"}
            </span>
          )}
          <span className="mt-1 text-[11px] font-medium uppercase tracking-[0.12em] text-[var(--ink-secondary)]">
            {stateHeading}
          </span>
        </div>
      </div>

      {voiceState === "SOFT_NUDGE_30S" ? (
        <div
          data-testid="soft-nudge-pill"
          className="rounded-full border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-3.5 py-1 text-xs font-medium text-[var(--signal-amber)]"
        >
          30s left — wrap up your point
        </div>
      ) : null}

      {voiceState === "GRACE_BUFFER" ? (
        <div
          data-testid="grace-buffer-pill"
          className="rounded-full border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-3.5 py-1 text-xs font-medium text-[var(--signal-amber)]"
        >
          Time is up — finish your thought (submits on pause)
        </div>
      ) : null}

      {thinkTimeActive &&
      (voiceState === "LISTENING_NORMAL" || voiceState === "SOFT_NUDGE_30S") ? (
        <div className="rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3.5 py-1 text-xs text-[var(--ink-secondary)]">
          Pause detected — keep speaking to continue, or wait to submit
        </div>
      ) : null}
    </div>
  );
}
