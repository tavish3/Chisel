import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionDetailResponse } from "../lib/types";
import {
  GRACE_BUFFER_HARD_CAP_MS,
  SILERO_REDEMPTION_MS,
  useInterviewStore,
} from "./interviewStore";

function makeVoiceSession(overrides: Partial<SessionDetailResponse> = {}): SessionDetailResponse {
  return {
    id: "voice-sess-1",
    parent_session_id: null,
    retake_type: null,
    preset_id: null,
    target_role: "Backend Engineer",
    title: "Backend Engineer — Technical",
    status: "in_progress",
    modality: "voice",
    eval_mode: "coach",
    round_type: "technical",
    persona: "friendly_peer",
    company_style: "none",
    candidate_level: "mid",
    target_level: "senior",
    stretch_role_coaching: true,
    adaptive_difficulty: true,
    current_difficulty_level: 3,
    current_phase: "core",
    current_question_index: 0,
    length_preset: "sprint_10m",
    time_limit_sec: 60,
    think_time_sec: 6,
    warmup_enabled: false,
    topic: "Distributed caching",
    jd_text: null,
    custom_description: null,
    resume_id: null,
    context_brief: null,
    question_plan: null,
    attempted_core_questions: 0,
    hints_used_count: 0,
    overall_score: null,
    letter_grade: null,
    created_at: "2026-12-16T00:00:00Z",
    evaluating_started_at: null,
    completed_at: null,
    turns: [],
    report: null,
    ...overrides,
  };
}

describe("interviewStore Voice State Machine", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useInterviewStore.getState().reset();
  });

  afterEach(() => {
    useInterviewStore.getState().reset();
    vi.useRealTimers();
  });

  it("transitions AI_SPEAKING -> LISTENING_NORMAL -> SOFT_NUDGE_30S -> GRACE_BUFFER -> SUBMITTING_TURN on breath pause", () => {
    const store = useInterviewStore.getState();
    store.initFromSession(makeVoiceSession({ time_limit_sec: 60, think_time_sec: 6 }));

    store.beginAiSpeaking();
    expect(useInterviewStore.getState().voiceState).toBe("AI_SPEAKING");

    // VAD callbacks during AI_SPEAKING must be strictly ignored
    store.handleVadSpeechEnd();
    expect(useInterviewStore.getState().thinkTimeActive).toBe(false);

    // TTS ends -> enters LISTENING_NORMAL with 60s countdown
    store.finishAiSpeaking();
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");
    expect(useInterviewStore.getState().remainingSec).toBe(60);

    // Advance 29s -> still LISTENING_NORMAL (31s left)
    vi.advanceTimersByTime(29_000);
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");
    expect(useInterviewStore.getState().remainingSec).toBe(31);

    // Advance 1s -> hits T == 30s -> SOFT_NUDGE_30S
    vi.advanceTimersByTime(1_000);
    expect(useInterviewStore.getState().voiceState).toBe("SOFT_NUDGE_30S");
    expect(useInterviewStore.getState().remainingSec).toBe(30);

    // Advance remaining 30s -> T == 0s -> GRACE_BUFFER
    vi.advanceTimersByTime(30_000);
    expect(useInterviewStore.getState().voiceState).toBe("GRACE_BUFFER");
    expect(useInterviewStore.getState().remainingSec).toBe(0);

    // Next VAD onSpeechEnd (800ms breath pause) submits immediately with timedOut=true
    store.handleVadSpeechEnd();
    const afterGrace = useInterviewStore.getState();
    expect(afterGrace.voiceState).toBe("SUBMITTING_TURN");
    expect(afterGrace.pendingVoiceSubmit?.timedOut).toBe(true);
  });

  it("enforces Think-Time timer (think_time_sec * 1000 - 800)ms and cancels on onSpeechStart", () => {
    expect(SILERO_REDEMPTION_MS).toBe(800);
    const store = useInterviewStore.getState();
    store.initFromSession(makeVoiceSession({ time_limit_sec: null, think_time_sec: 6 }));

    store.beginAiSpeaking();
    store.finishAiSpeaking();
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");

    // VAD fires onSpeechEnd -> starts Think-Time timer for 6*1000 - 800 = 5200ms
    store.handleVadSpeechEnd();
    expect(useInterviewStore.getState().thinkTimeActive).toBe(true);

    // Advance 4000ms (< 5200ms) then candidate resumes speaking -> cancels Think-Time timer
    vi.advanceTimersByTime(4_000);
    store.handleVadSpeechStart();
    expect(useInterviewStore.getState().thinkTimeActive).toBe(false);
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");

    // Advancing past original 5200ms must NOT submit because speech restarted
    vi.advanceTimersByTime(3_000);
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");
    expect(useInterviewStore.getState().pendingVoiceSubmit).toBeNull();

    // New silence -> expires after 5200ms -> submits with timedOut=false
    store.handleVadSpeechEnd();
    vi.advanceTimersByTime(5_199);
    expect(useInterviewStore.getState().voiceState).toBe("LISTENING_NORMAL");
    vi.advanceTimersByTime(1);
    const submitted = useInterviewStore.getState();
    expect(submitted.voiceState).toBe("SUBMITTING_TURN");
    expect(submitted.pendingVoiceSubmit?.timedOut).toBe(false);
  });

  it("enforces +8000ms hard safety cap on GRACE_BUFFER when candidate keeps talking", () => {
    const store = useInterviewStore.getState();
    store.initFromSession(makeVoiceSession({ time_limit_sec: 60, think_time_sec: 6 }));
    store.beginAiSpeaking();
    store.finishAiSpeaking();

    vi.advanceTimersByTime(60_000);
    expect(useInterviewStore.getState().voiceState).toBe("GRACE_BUFFER");

    // Hard safety cap at +8000ms
    vi.advanceTimersByTime(GRACE_BUFFER_HARD_CAP_MS - 1);
    expect(useInterviewStore.getState().voiceState).toBe("GRACE_BUFFER");

    vi.advanceTimersByTime(1);
    const cur = useInterviewStore.getState();
    expect(cur.voiceState).toBe("SUBMITTING_TURN");
    expect(cur.pendingVoiceSubmit?.timedOut).toBe(true);
  });

  it("freezes timers, bumps discard nonce, and clears Repeat buffer on Pause", () => {
    const store = useInterviewStore.getState();
    store.initFromSession(makeVoiceSession({ time_limit_sec: 90, think_time_sec: 5 }));
    store.setTtsAudio("UklGRg==");
    store.beginAiSpeaking();
    store.finishAiSpeaking();

    vi.advanceTimersByTime(10_000);
    expect(useInterviewStore.getState().remainingSec).toBe(80);
    store.handleVadSpeechEnd();
    expect(useInterviewStore.getState().thinkTimeActive).toBe(true);

    const beforeDiscard = useInterviewStore.getState().voiceBufferDiscardNonce;
    store.pauseVoiceTurn();

    const paused = useInterviewStore.getState();
    expect(paused.voiceState).toBe("IDLE");
    expect(paused.thinkTimeActive).toBe(false);
    expect(paused.remainingSec).toBe(90);
    expect(paused.lastTtsAudioBase64).toBeNull();
    expect(paused.voiceBufferDiscardNonce).toBe(beforeDiscard + 1);

    // Advancing time after pause must not trigger Think-Time or Answer timer
    vi.advanceTimersByTime(100_000);
    expect(useInterviewStore.getState().voiceState).toBe("IDLE");
    expect(useInterviewStore.getState().pendingVoiceSubmit).toBeNull();
  });

  it("clears voice timers and preserves AI_SPEAKING cleanly on finishVoiceSession and terminal initFromSession", () => {
    const store = useInterviewStore.getState();
    store.initFromSession(makeVoiceSession({ time_limit_sec: 60, think_time_sec: 6 }));
    store.setTtsAudio("UklGRg==");
    store.beginAiSpeaking();

    store.finishVoiceSession({ preserveAiSpeaking: true });
    expect(useInterviewStore.getState().voiceState).toBe("AI_SPEAKING");
    expect(useInterviewStore.getState().remainingSec).toBeNull();

    // Terminal refresh while TTS is still playing keeps AI_SPEAKING and Repeat buffer intact
    store.initFromSession(
      makeVoiceSession({
        status: "evaluating",
        current_phase: "finished",
        current_question_index: -1,
      }),
    );
    expect(useInterviewStore.getState().voiceState).toBe("AI_SPEAKING");
    expect(useInterviewStore.getState().lastTtsAudioBase64).toBe("UklGRg==");

    // Audio ends after session finished -> transitions cleanly to IDLE
    store.finishVoiceSession();
    expect(useInterviewStore.getState().voiceState).toBe("IDLE");
    vi.advanceTimersByTime(100_000);
    expect(useInterviewStore.getState().pendingVoiceSubmit).toBeNull();
  });
});
