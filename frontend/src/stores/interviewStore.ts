import { create } from "zustand";

import type {
  InterviewPhase,
  SessionDetailResponse,
  SessionStatus,
  SessionTurnItem,
} from "../lib/types";

export type VoiceState =
  | "IDLE"
  | "AI_SPEAKING"
  | "LISTENING_NORMAL"
  | "SOFT_NUDGE_30S"
  | "GRACE_BUFFER"
  | "SUBMITTING_TURN";

export const SILERO_REDEMPTION_MS = 800;
export const SOFT_NUDGE_THRESHOLD_SEC = 30;
export const GRACE_BUFFER_HARD_CAP_MS = 8000;

let answerIntervalId: ReturnType<typeof setInterval> | null = null;
let thinkTimeoutId: ReturnType<typeof setTimeout> | null = null;
let graceTimeoutId: ReturnType<typeof setTimeout> | null = null;
let submitNonceCounter = 0;

function clearAllVoiceTimers(): void {
  if (answerIntervalId !== null) {
    clearInterval(answerIntervalId);
    answerIntervalId = null;
  }
  if (thinkTimeoutId !== null) {
    clearTimeout(thinkTimeoutId);
    thinkTimeoutId = null;
  }
  if (graceTimeoutId !== null) {
    clearTimeout(graceTimeoutId);
    graceTimeoutId = null;
  }
}

interface InterviewStoreState {
  sessionId: string | null;
  session: SessionDetailResponse | null;
  turns: SessionTurnItem[];
  phase: InterviewPhase;
  currentQuestionIndex: number;
  currentDifficultyLevel: number;
  latestCoachFeedback: string | null;
  scratchpadText: string;
  scratchpadShared: boolean;
  scratchpadOpen: boolean;
  isStarting: boolean;
  isStreaming: boolean;
  error: string | null;

  // Voice Mode state machine (Section 7.1)
  voiceState: VoiceState;
  timeLimitSec: number | null;
  thinkTimeSec: number;
  remainingSec: number | null;
  thinkTimeActive: boolean;
  captionsVisible: boolean;
  ttsFallbackActive: boolean;
  lastTtsAudioBase64: string | null;
  pendingVoiceSubmit: { timedOut: boolean; nonce: number } | null;
  voiceBufferDiscardNonce: number;

  initFromSession: (detail: SessionDetailResponse) => void;
  appendTurn: (turn: SessionTurnItem) => void;
  setProgress: (
    phase: InterviewPhase,
    questionIndex: number,
    difficultyLevel: number,
  ) => void;
  setCoachFeedback: (feedback: string | null) => void;
  setSessionStatus: (status: SessionStatus) => void;
  setScratchpadText: (text: string) => void;
  setScratchpadShared: (shared: boolean) => void;
  setScratchpadOpen: (open: boolean) => void;
  setStarting: (starting: boolean) => void;
  setStreaming: (streaming: boolean) => void;
  setError: (error: string | null) => void;

  beginAiSpeaking: () => void;
  finishAiSpeaking: () => void;
  handleVadSpeechStart: () => void;
  handleVadSpeechEnd: () => void;
  manualDoneSpeaking: () => void;
  pauseVoiceTurn: () => void;
  finishVoiceSession: (options?: { preserveAiSpeaking?: boolean }) => void;
  setTtsAudio: (audioBase64: string | null) => void;
  activateTtsFallback: () => void;
  setCaptionsVisible: (visible: boolean) => void;
  toggleCaptions: () => void;
  clearPendingVoiceSubmit: () => void;
  reset: () => void;
}

const initialState = {
  sessionId: null as string | null,
  session: null as SessionDetailResponse | null,
  turns: [] as SessionTurnItem[],
  phase: "core" as InterviewPhase,
  currentQuestionIndex: 0,
  currentDifficultyLevel: 3,
  latestCoachFeedback: null as string | null,
  scratchpadText: "",
  scratchpadShared: false,
  scratchpadOpen: false,
  isStarting: false,
  isStreaming: false,
  error: null as string | null,

  voiceState: "IDLE" as VoiceState,
  timeLimitSec: null as number | null,
  thinkTimeSec: 6,
  remainingSec: null as number | null,
  thinkTimeActive: false,
  captionsVisible: false,
  ttsFallbackActive: false,
  lastTtsAudioBase64: null as string | null,
  pendingVoiceSubmit: null as { timedOut: boolean; nonce: number } | null,
  voiceBufferDiscardNonce: 0,
};

export const useInterviewStore = create<InterviewStoreState>((set, get) => {
  const triggerSubmit = (timedOut: boolean) => {
    clearAllVoiceTimers();
    submitNonceCounter += 1;
    set({
      voiceState: "SUBMITTING_TURN",
      thinkTimeActive: false,
      pendingVoiceSubmit: { timedOut, nonce: submitNonceCounter },
    });
  };

  return {
    ...initialState,

    initFromSession: (detail) =>
      set((state) => {
        const sameSession = state.sessionId === detail.id;
        const isTerminal =
          detail.status !== "in_progress" && detail.status !== "setup";
        if (!sameSession || detail.status === "paused" || isTerminal) {
          clearAllVoiceTimers();
        }
        const lastCoach =
          [...detail.turns].reverse().find((t) => t.coach_feedback)?.coach_feedback ?? null;
        return {
          sessionId: detail.id,
          session: detail,
          turns: detail.turns,
          phase: detail.current_phase,
          currentQuestionIndex: detail.current_question_index,
          currentDifficultyLevel: detail.current_difficulty_level,
          latestCoachFeedback: lastCoach,
          scratchpadText: sameSession ? state.scratchpadText : "",
          scratchpadShared: sameSession ? state.scratchpadShared : false,
          scratchpadOpen: sameSession ? state.scratchpadOpen : false,
          timeLimitSec: detail.time_limit_sec,
          thinkTimeSec: detail.think_time_sec,
          remainingSec: isTerminal
            ? null
            : sameSession
              ? state.remainingSec
              : detail.time_limit_sec,
          voiceState:
            !sameSession || detail.status === "paused"
              ? "IDLE"
              : isTerminal
                ? state.voiceState === "AI_SPEAKING"
                  ? "AI_SPEAKING"
                  : "IDLE"
                : state.voiceState,
          thinkTimeActive:
            !sameSession || detail.status === "paused" || isTerminal
              ? false
              : state.thinkTimeActive,
          captionsVisible: sameSession ? state.captionsVisible : false,
          ttsFallbackActive: sameSession ? state.ttsFallbackActive : false,
          lastTtsAudioBase64:
            !sameSession || detail.status === "paused" ? null : state.lastTtsAudioBase64,
          pendingVoiceSubmit:
            !sameSession || isTerminal ? null : state.pendingVoiceSubmit,
          error: null,
        };
      }),

    appendTurn: (turn) =>
      set((state) => {
        const exists = state.turns.some((t) => t.turn_index === turn.turn_index);
        if (exists) {
          return state;
        }
        return { turns: [...state.turns, turn] };
      }),

    setProgress: (phase, currentQuestionIndex, currentDifficultyLevel) =>
      set({ phase, currentQuestionIndex, currentDifficultyLevel }),

    setCoachFeedback: (latestCoachFeedback) => set({ latestCoachFeedback }),

    setSessionStatus: (status) =>
      set((state) => ({
        session: state.session ? { ...state.session, status } : null,
      })),

    setScratchpadText: (scratchpadText) => set({ scratchpadText }),
    setScratchpadShared: (scratchpadShared) => set({ scratchpadShared }),
    setScratchpadOpen: (scratchpadOpen) => set({ scratchpadOpen }),
    setStarting: (isStarting) => set({ isStarting }),
    setStreaming: (isStreaming) => set({ isStreaming }),
    setError: (error) => set({ error }),

    beginAiSpeaking: () => {
      clearAllVoiceTimers();
      set({
        voiceState: "AI_SPEAKING",
        thinkTimeActive: false,
        pendingVoiceSubmit: null,
      });
    },

    finishAiSpeaking: () => {
      clearAllVoiceTimers();
      const { timeLimitSec } = get();
      const initialListeningState: VoiceState =
        timeLimitSec !== null && timeLimitSec <= SOFT_NUDGE_THRESHOLD_SEC
          ? "SOFT_NUDGE_30S"
          : "LISTENING_NORMAL";

      set({
        voiceState: initialListeningState,
        remainingSec: timeLimitSec,
        thinkTimeActive: false,
        pendingVoiceSubmit: null,
      });

      if (timeLimitSec === null) {
        return;
      }

      answerIntervalId = setInterval(() => {
        const cur = get();
        if (cur.voiceState !== "LISTENING_NORMAL" && cur.voiceState !== "SOFT_NUDGE_30S") {
          if (answerIntervalId !== null) {
            clearInterval(answerIntervalId);
            answerIntervalId = null;
          }
          return;
        }

        const nextRem = (cur.remainingSec ?? 1) - 1;
        if (nextRem <= 0) {
          if (answerIntervalId !== null) {
            clearInterval(answerIntervalId);
            answerIntervalId = null;
          }
          if (thinkTimeoutId !== null) {
            clearTimeout(thinkTimeoutId);
            thinkTimeoutId = null;
          }
          set({
            remainingSec: 0,
            thinkTimeActive: false,
            voiceState: "GRACE_BUFFER",
          });
          graceTimeoutId = setTimeout(() => {
            graceTimeoutId = null;
            if (get().voiceState === "GRACE_BUFFER") {
              triggerSubmit(true);
            }
          }, GRACE_BUFFER_HARD_CAP_MS);
          return;
        }

        if (nextRem <= SOFT_NUDGE_THRESHOLD_SEC) {
          set({
            remainingSec: nextRem,
            voiceState: "SOFT_NUDGE_30S",
          });
        } else {
          set({
            remainingSec: nextRem,
            voiceState: "LISTENING_NORMAL",
          });
        }
      }, 1000);
    },

    handleVadSpeechStart: () => {
      const cur = get();
      if (
        cur.voiceState !== "LISTENING_NORMAL" &&
        cur.voiceState !== "SOFT_NUDGE_30S" &&
        cur.voiceState !== "GRACE_BUFFER"
      ) {
        return;
      }
      if (thinkTimeoutId !== null) {
        clearTimeout(thinkTimeoutId);
        thinkTimeoutId = null;
      }
      if (cur.thinkTimeActive) {
        set({ thinkTimeActive: false });
      }
    },

    handleVadSpeechEnd: () => {
      const cur = get();
      if (cur.voiceState === "GRACE_BUFFER") {
        triggerSubmit(true);
        return;
      }
      if (cur.voiceState !== "LISTENING_NORMAL" && cur.voiceState !== "SOFT_NUDGE_30S") {
        return;
      }
      if (thinkTimeoutId !== null) {
        clearTimeout(thinkTimeoutId);
        thinkTimeoutId = null;
      }
      const delayMs = Math.max(0, cur.thinkTimeSec * 1000 - SILERO_REDEMPTION_MS);
      set({ thinkTimeActive: true });
      thinkTimeoutId = setTimeout(() => {
        thinkTimeoutId = null;
        const latest = get();
        if (
          latest.voiceState === "LISTENING_NORMAL" ||
          latest.voiceState === "SOFT_NUDGE_30S"
        ) {
          triggerSubmit(false);
        }
      }, delayMs);
    },

    manualDoneSpeaking: () => {
      const cur = get();
      if (
        cur.voiceState !== "LISTENING_NORMAL" &&
        cur.voiceState !== "SOFT_NUDGE_30S" &&
        cur.voiceState !== "GRACE_BUFFER"
      ) {
        return;
      }
      triggerSubmit(cur.voiceState === "GRACE_BUFFER");
    },

    pauseVoiceTurn: () => {
      clearAllVoiceTimers();
      set((state) => ({
        voiceState: "IDLE",
        remainingSec: state.timeLimitSec,
        thinkTimeActive: false,
        lastTtsAudioBase64: null,
        pendingVoiceSubmit: null,
        voiceBufferDiscardNonce: state.voiceBufferDiscardNonce + 1,
      }));
    },

    finishVoiceSession: (options) => {
      clearAllVoiceTimers();
      set((state) => ({
        voiceState:
          options?.preserveAiSpeaking && state.voiceState === "AI_SPEAKING"
            ? "AI_SPEAKING"
            : "IDLE",
        remainingSec: null,
        thinkTimeActive: false,
        pendingVoiceSubmit: null,
        voiceBufferDiscardNonce: state.voiceBufferDiscardNonce + 1,
      }));
    },

    setTtsAudio: (lastTtsAudioBase64) =>
      set({
        lastTtsAudioBase64,
        ttsFallbackActive: false,
      }),

    activateTtsFallback: () =>
      set({
        ttsFallbackActive: true,
        captionsVisible: true,
        lastTtsAudioBase64: null,
      }),

    setCaptionsVisible: (captionsVisible) => set({ captionsVisible }),
    toggleCaptions: () => set((state) => ({ captionsVisible: !state.captionsVisible })),
    clearPendingVoiceSubmit: () => set({ pendingVoiceSubmit: null }),

    reset: () => {
      clearAllVoiceTimers();
      set(initialState);
    },
  };
});

