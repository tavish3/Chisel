// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const wsMocks = vi.hoisted(() => {
  const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
  const instance = {
    on: vi.fn((event: string, cb: (...args: unknown[]) => void) => {
      const arr = listeners.get(event) ?? [];
      arr.push(cb);
      listeners.set(event, arr);
    }),
    load: vi.fn(async () => {
      for (const cb of listeners.get("ready") ?? []) {
        cb(12.5);
      }
    }),
    setTime: vi.fn(),
    play: vi.fn(async () => {}),
    pause: vi.fn(),
    playPause: vi.fn(async () => {}),
    getDuration: vi.fn(() => 12.5),
    destroy: vi.fn(),
  };
  const create = vi.fn(() => instance);
  const emit = (event: string, ...args: unknown[]) => {
    for (const cb of listeners.get(event) ?? []) {
      cb(...args);
    }
  };
  return { create, instance, listeners, emit };
});

vi.mock("wavesurfer.js", () => ({
  default: {
    create: wsMocks.create,
  },
}));

import { sessionsApi } from "../../lib/api";
import type { SessionDetailResponse, User } from "../../lib/types";
import { ReportPage } from "../../pages/ReportPage";

const TEST_USER: User = {
  id: "user-v1",
  email: "voice@studio.local",
  display_name: "Voice Tester",
  is_demo: false,
};

function makeVoiceReportSession(): SessionDetailResponse {
  return {
    id: "sess-voice-1",
    parent_session_id: null,
    retake_type: null,
    preset_id: null,
    target_role: "Backend Engineer",
    title: "Backend Engineer — Voice Technical",
    status: "completed",
    modality: "voice",
    eval_mode: "coach",
    round_type: "technical",
    persona: "bar_raiser",
    company_style: "none",
    candidate_level: "mid",
    target_level: "senior",
    stretch_role_coaching: true,
    adaptive_difficulty: false,
    current_difficulty_level: 4,
    current_phase: "finished",
    current_question_index: 1,
    length_preset: "sprint_10m",
    time_limit_sec: 120,
    think_time_sec: 6,
    warmup_enabled: false,
    topic: "Caching & Queues",
    jd_text: null,
    custom_description: null,
    resume_id: null,
    context_brief: null,
    question_plan: [
      { index: 0, question: "Explain Redis caching.", competency: "Architecture", target_depth: 4 },
      { index: 1, question: "Explain dead-letter queues.", competency: "Reliability", target_depth: 4 },
    ],
    attempted_core_questions: 2,
    hints_used_count: 0,
    overall_score: 86,
    letter_grade: "A-",
    created_at: "2026-12-16T00:00:00Z",
    evaluating_started_at: "2026-12-16T00:05:00Z",
    completed_at: "2026-12-16T00:06:00Z",
    turns: [
      {
        id: "t-0",
        turn_index: 0,
        phase: "core",
        question_index: 0,
        speaker: "interviewer",
        action_type: "question",
        transcript: "Explain Redis caching.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:01:00Z",
      },
      {
        id: "t-1",
        turn_index: 1,
        phase: "core",
        question_index: 0,
        speaker: "candidate",
        action_type: "answer",
        transcript: "We deployed Redis Cluster with singleflight coalescing.",
        word_timestamps: [{ word: "We", start_ms: 100, end_ms: 250 }],
        audio_path: "sessions/sess-voice-1/turn_1.webm",
        duration_sec: 8.2,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:02:00Z",
      },
      {
        id: "t-2",
        turn_index: 2,
        phase: "core",
        question_index: 1,
        speaker: "interviewer",
        action_type: "question",
        transcript: "Explain dead-letter queues.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:03:00Z",
      },
      {
        id: "t-3",
        turn_index: 3,
        phase: "core",
        question_index: 1,
        speaker: "candidate",
        action_type: "answer",
        transcript: "Dead-letter queues isolate poison messages safely.",
        word_timestamps: [{ word: "Dead-letter", start_ms: 200, end_ms: 600 }],
        audio_path: "sessions/sess-voice-1/turn_3.webm",
        duration_sec: 12.5,
        scratchpad_snapshot: null,
        timed_out: true,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:04:00Z",
      },
    ],
    report: {
      id: "rep-v1",
      session_id: "sess-voice-1",
      rubric_scores: [
        { pillar: "Technical Accuracy", score: 8.6, rationale: "Solid." },
        { pillar: "Architectural Depth", score: 8.6, rationale: "Solid." },
        { pillar: "Trade-off Analysis", score: 8.6, rationale: "Solid." },
        { pillar: "Edge Cases & Reliability", score: 8.6, rationale: "Solid." },
        { pillar: "Communication Clarity", score: 8.6, rationale: "Solid." },
      ],
      question_evaluations: [
        {
          question_index: 0,
          question_text: "Explain Redis caching.",
          score: 9.0,
          evidence_quote: "We deployed Redis Cluster with singleflight coalescing.",
          whats_good: "Clear stampede protection.",
          whats_missing: "Eviction details.",
          how_to_improve: "Add TTL jitter.",
          confidence: "high",
          confidence_reason: "Concrete design.",
          timed_out: false,
          timeout_diagnosis: null,
          own_voice_rewrite: "Tighter Redis summary.",
        },
        {
          question_index: 1,
          question_text: "Explain dead-letter queues.",
          score: 8.0,
          evidence_quote: "Dead-letter queues isolate poison messages safely.",
          whats_good: "Identified poison message isolation.",
          whats_missing: "Replay tooling.",
          how_to_improve: "State replay SLA first.",
          confidence: "medium",
          confidence_reason: "Timed out before covering replay.",
          timed_out: true,
          timeout_diagnosis: "Lead with retry ceiling and DLQ alert threshold in the first 20s.",
          own_voice_rewrite: "Tighter DLQ summary.",
        },
      ],
      annotated_transcript: [
        {
          turn_index: 1,
          text: "singleflight coalescing",
          start_ms: 2100,
          end_ms: 3400,
          label: "strong",
          tooltip_note: "Strong concurrency control detail.",
        },
        {
          turn_index: 3,
          text: "isolate poison messages safely",
          start_ms: 4500,
          end_ms: 6200,
          label: "strong",
          tooltip_note: "Good reliability framing.",
        },
      ],
      red_flags: [],
      areas_of_improvement: [
        {
          area: "Pacing Under Time Limits",
          priority: "medium",
          actionable_tip: "State the core invariant in the first 15 seconds.",
        },
      ],
      voice_delivery_metrics: {
        average_wpm: 138,
        pace_assessment: "optimal",
        total_filler_count: 2,
        fillers_per_minute: 1.5,
        filler_breakdown: { um: 2 },
        long_silences: [{ turn_index: 3, start_ms: 7000, duration_ms: 2900 }],
        rambling_turn_indices: [3],
        summary: "Averaged 138 WPM (optimal conversational pacing).",
      },
      closing_questions_grade: null,
      retake_comparison: null,
      created_at: "2026-12-16T00:06:00Z",
    },
  };
}

describe("SyncedWaveformPlayer & Voice Delivery Report Tab", () => {
  beforeEach(() => {
    wsMocks.listeners.clear();
    wsMocks.create.mockClear();
    wsMocks.instance.load.mockClear();
    wsMocks.instance.load.mockImplementation(async () => {
      wsMocks.emit("ready", 12.5);
    });
    wsMocks.instance.setTime.mockClear();
    wsMocks.instance.play.mockClear();
    wsMocks.instance.pause.mockClear();
    wsMocks.instance.playPause.mockClear();
    wsMocks.instance.destroy.mockClear();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("initializes WaveSurfer MediaElement with fixed height, switches turns on segment click, and renders Voice Delivery tab", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(makeVoiceReportSession());
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/session/sess-voice-1/report"]}>
          <Routes>
            <Route path="/session/:id/report" element={<ReportPage user={TEST_USER} />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    // Switch to Voice Delivery tab and verify metrics + timeout diagnosis
    const deliveryTab = await screen.findByRole("tab", { name: /Voice Delivery/i });
    fireEvent.click(deliveryTab);

    const deliveryPanel = await screen.findByTestId("voice-delivery-tab");
    expect(deliveryPanel.textContent).toContain("138 WPM");
    expect(deliveryPanel.textContent).toContain("OPTIMAL PACE");
    expect(deliveryPanel.textContent).toContain("Lead with retry ceiling");
    expect(deliveryPanel.textContent).toContain("Turn 3");

    // Switch to Transcript & Critique tab
    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    await screen.findByTestId("synced-waveform-player");

    expect(wsMocks.create).toHaveBeenCalledWith(
      expect.objectContaining({
        backend: "MediaElement",
        height: 68,
      }),
    );

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/1");
    });

    // Click annotated segment on Turn 3 -> switches audio URL to turn 3 and seeks to 4.5s
    const turn3SegmentBtn = screen.getByRole("button", { name: /isolate poison messages safely/i });
    fireEvent.click(turn3SegmentBtn);

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/3");
      expect(wsMocks.instance.setTime).toHaveBeenCalledWith(4.5);
      expect(wsMocks.instance.play).toHaveBeenCalled();
    });
  });

  it("allows switching turn pills after segment seek/pause and does not auto-play when switching report tabs", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(makeVoiceReportSession());
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/session/sess-voice-1/report"]}>
          <Routes>
            <Route path="/session/:id/report" element={<ReportPage user={TEST_USER} />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole("tab", { name: /Transcript & Critique/i }));
    await screen.findByTestId("synced-waveform-player");

    // Click highlighted segment on Turn 3 -> seeks & plays Turn 3
    fireEvent.click(screen.getByRole("button", { name: /isolate poison messages safely/i }));
    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/3");
      expect(wsMocks.instance.play).toHaveBeenCalledTimes(1);
    });

    // Simulate pausing and then switching turn pill to Q1 (T1) -> must switch and stay paused
    wsMocks.emit("pause");
    wsMocks.instance.load.mockClear();
    wsMocks.instance.setTime.mockClear();
    wsMocks.instance.play.mockClear();

    const q1Pill = screen.getByRole("button", { name: "Q1 (T1)" });
    const q2Pill = screen.getByRole("button", { name: "Q2 (T3)" });
    fireEvent.click(q1Pill);

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/1");
    });
    expect(q1Pill.className).toContain("bg-[var(--ink-primary)]");
    expect(q2Pill.className).not.toContain("bg-[var(--ink-primary)]");
    expect(wsMocks.instance.setTime).not.toHaveBeenCalled();
    expect(wsMocks.instance.play).not.toHaveBeenCalled();

    // Seek Turn 3 again, switch away to Overview/Voice Delivery, then return -> must NOT auto-play
    fireEvent.click(screen.getByRole("button", { name: /isolate poison messages safely/i }));
    await waitFor(() => {
      expect(wsMocks.instance.play).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByRole("tab", { name: /Overview/i }));
    expect(wsMocks.instance.destroy).toHaveBeenCalled();

    wsMocks.instance.load.mockClear();
    wsMocks.instance.setTime.mockClear();
    wsMocks.instance.play.mockClear();

    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    await screen.findByTestId("synced-waveform-player");

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/1");
    });
    expect(wsMocks.instance.setTime).not.toHaveBeenCalled();
    expect(wsMocks.instance.play).not.toHaveBeenCalled();

    // Voice Delivery "Listen" jumps directly to Turn 3 without loading Turn 1 first,
    // and leaving + returning to Transcript & Critique does not replay that Listen request
    fireEvent.click(screen.getByRole("tab", { name: /Voice Delivery/i }));
    wsMocks.instance.load.mockClear();
    wsMocks.instance.setTime.mockClear();
    wsMocks.instance.play.mockClear();

    fireEvent.click(await screen.findByRole("button", { name: /^Listen$/i }));
    await screen.findByTestId("synced-waveform-player");

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/3");
      expect(wsMocks.instance.setTime).toHaveBeenCalledWith(7);
      expect(wsMocks.instance.play).toHaveBeenCalledTimes(1);
    });
    expect(wsMocks.instance.load).not.toHaveBeenCalledWith("/api/audio/sess-voice-1/1");

    fireEvent.click(screen.getByRole("tab", { name: /Voice Delivery/i }));
    wsMocks.instance.load.mockClear();
    wsMocks.instance.setTime.mockClear();
    wsMocks.instance.play.mockClear();

    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    await screen.findByTestId("synced-waveform-player");
    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/1");
    });
    expect(wsMocks.instance.setTime).not.toHaveBeenCalled();
    expect(wsMocks.instance.play).not.toHaveBeenCalled();
  });

  it("reloads turn audio when navigating directly to a parent voice session report", async () => {
    const childSession = makeVoiceReportSession();
    const parentSession = {
      ...makeVoiceReportSession(),
      id: "sess-voice-parent",
      title: "Parent Session — Voice Technical",
    };
    childSession.parent_session_id = "sess-voice-parent";
    childSession.report = {
      ...childSession.report!,
      retake_comparison: {
        parent_session_id: "sess-voice-parent",
        retake_type: "polish",
        score_delta: 10,
        pillar_deltas: {},
        improvements_verified: ["Better metrics"],
        remaining_gaps: ["None"],
        verdict: "Improved.",
      },
    };

    vi.spyOn(sessionsApi, "get").mockImplementation(async (sid) =>
      sid === "sess-voice-parent" ? parentSession : childSession,
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/session/sess-voice-1/report"]}>
          <Routes>
            <Route path="/session/:id/report" element={<ReportPage user={TEST_USER} />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole("tab", { name: /Transcript & Critique/i }));
    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/1");
    });

    fireEvent.click(screen.getByRole("tab", { name: /Overview/i }));
    fireEvent.click(await screen.findByRole("link", { name: /View Parent Report/i }));

    expect(await screen.findByText("Parent Session — Voice Technical")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-parent/1");
    });
  });

  it("preserves Voice Delivery Listen seek across React StrictMode async mount", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(makeVoiceReportSession());
    wsMocks.instance.load.mockImplementation(
      () =>
        new Promise((resolve) => {
          setTimeout(() => {
            wsMocks.emit("ready", 12.5);
            resolve();
          }, 15);
        }),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <StrictMode>
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={["/session/sess-voice-1/report"]}>
            <Routes>
              <Route path="/session/:id/report" element={<ReportPage user={TEST_USER} />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </StrictMode>,
    );

    fireEvent.click(await screen.findByRole("tab", { name: /Voice Delivery/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Listen$/i }));
    await screen.findByTestId("synced-waveform-player");

    await waitFor(() => {
      expect(wsMocks.instance.load).toHaveBeenCalledWith("/api/audio/sess-voice-1/3");
      expect(wsMocks.instance.setTime).toHaveBeenCalledWith(7);
      expect(wsMocks.instance.play).toHaveBeenCalled();
    });
  });
});
