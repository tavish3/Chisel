import { create } from "zustand";

import type {
  InterviewPhase,
  SessionDetailResponse,
  SessionStatus,
  SessionTurnItem,
} from "../lib/types";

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
};

export const useInterviewStore = create<InterviewStoreState>((set) => ({
  ...initialState,

  initFromSession: (detail) =>
    set((state) => {
      const sameSession = state.sessionId === detail.id;
      const lastCoach = [...detail.turns]
        .reverse()
        .find((t) => t.coach_feedback)?.coach_feedback ?? null;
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
  reset: () => set(initialState),
}));
