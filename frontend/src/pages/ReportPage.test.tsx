// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { sessionsApi } from "../lib/api";
import type { SessionDetailResponse, User } from "../lib/types";
import { ReportPage } from "./ReportPage";

const TEST_USER: User = {
  id: "user-1",
  email: "tester@studio.local",
  display_name: "Alex Tester",
  is_demo: false,
};

function makeSession(overrides: Partial<SessionDetailResponse> = {}): SessionDetailResponse {
  return {
    id: "sess-1",
    parent_session_id: null,
    retake_type: null,
    preset_id: "nodejs-backend",
    target_role: "Backend Engineer",
    title: "Backend Engineer — Technical",
    status: "completed",
    modality: "text",
    eval_mode: "exam",
    round_type: "technical",
    persona: "skeptical_hiring_manager",
    company_style: "none",
    candidate_level: "mid",
    target_level: "senior",
    stretch_role_coaching: true,
    adaptive_difficulty: true,
    current_difficulty_level: 4,
    current_phase: "finished",
    current_question_index: 0,
    length_preset: "sprint_10m",
    time_limit_sec: null,
    think_time_sec: 6,
    warmup_enabled: true,
    topic: "Caching",
    jd_text: null,
    custom_description: null,
    resume_id: null,
    context_brief: null,
    question_plan: [
      {
        index: 0,
        question: "Design a distributed cache layer.",
        competency: "Architectural Depth",
        target_depth: 4,
      },
    ],
    attempted_core_questions: 1,
    hints_used_count: 0,
    overall_score: 84,
    letter_grade: "A-",
    created_at: "2026-12-16T00:00:00Z",
    evaluating_started_at: "2026-12-16T00:05:00Z",
    completed_at: "2026-12-16T00:06:00Z",
    turns: [
      {
        id: "t-0",
        turn_index: 0,
        phase: "warmup",
        question_index: -1,
        speaker: "interviewer",
        action_type: "question",
        transcript: "Tell me about yourself.",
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
        phase: "warmup",
        question_index: -1,
        speaker: "candidate",
        action_type: "answer",
        transcript: "I have 4 years building APIs.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:01:30Z",
      },
      {
        id: "t-2",
        turn_index: 2,
        phase: "core",
        question_index: 0,
        speaker: "interviewer",
        action_type: "question",
        transcript: "Design a distributed cache layer.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:02:00Z",
      },
      {
        id: "t-3",
        turn_index: 3,
        phase: "core",
        question_index: 0,
        speaker: "candidate",
        action_type: "clarify",
        transcript: "What stale read window is acceptable?",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: "smart",
        coach_feedback: null,
        created_at: "2026-12-16T00:02:20Z",
      },
      {
        id: "t-4",
        turn_index: 4,
        phase: "core",
        question_index: 0,
        speaker: "candidate",
        action_type: "answer",
        transcript: "We used Redis Cluster with singleflight coalescing and cut latency to 85ms.",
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
        id: "t-5",
        turn_index: 5,
        phase: "closing",
        question_index: -1,
        speaker: "candidate",
        action_type: "answer",
        transcript: "How do you measure reliability?",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T00:04:00Z",
      },
    ],
    report: {
      id: "rep-1",
      session_id: "sess-1",
      rubric_scores: [
        { pillar: "Technical Accuracy", score: 8.5, rationale: "Accurate Redis semantics." },
        { pillar: "Architectural Depth", score: 8.0, rationale: "Good coalescing insight." },
        { pillar: "Trade-off Analysis", score: 9.0, rationale: "Strong scoping." },
        { pillar: "Edge Cases & Reliability", score: 8.0, rationale: "Mentioned hot keys." },
        { pillar: "Communication Clarity", score: 8.5, rationale: "Clear pacing." },
      ],
      question_evaluations: [
        {
          question_index: 0,
          question_text: "Design a distributed cache layer.",
          score: 8.5,
          evidence_quote: "We used Redis Cluster with singleflight coalescing and cut latency to 85ms.",
          whats_good: "Scoped stale-read tolerance first and cited singleflight.",
          whats_missing: "Did not mention consistent hashing failover.",
          how_to_improve: "Detail shard rebalancing under node loss.",
          confidence: "high",
          confidence_reason: "Direct architecture + concrete latency metric.",
          timed_out: false,
          timeout_diagnosis: null,
          own_voice_rewrite:
            "After confirming a 5-second stale tolerance, I would deploy Redis Cluster with singleflight...",
        },
      ],
      annotated_transcript: [
        {
          turn_index: 4,
          text: "singleflight coalescing and cut latency to 85ms",
          start_ms: null,
          end_ms: null,
          label: "strong",
          tooltip_note: "Strong concrete mechanism plus measurable outcome.",
        },
      ],
      red_flags: [
        {
          category: "missing_metrics",
          severity: "warning",
          evidence_quote: "We used Redis Cluster",
          explanation: "Cache hit ratio was omitted.",
        },
      ],
      areas_of_improvement: [
        {
          area: "Failover Topology",
          priority: "high",
          actionable_tip: "Quantify replication lag and shard failover budget.",
        },
      ],
      voice_delivery_metrics: null,
      closing_questions_grade: {
        score: 8.5,
        feedback: "Asked a relevant reliability engineering question.",
      },
      retake_comparison: null,
      created_at: "2026-12-16T00:06:00Z",
    },
    ...overrides,
  };
}

class MockEventSource {
  static instances: MockEventSource[] = [];
  url: string;
  listeners: Record<string, Array<(e: Event) => void>> = {};
  readyState = 1;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (e: Event) => void) {
    this.listeners[type] = this.listeners[type] ?? [];
    this.listeners[type].push(cb);
  }

  removeEventListener(type: string, cb: (e: Event) => void) {
    this.listeners[type] = (this.listeners[type] ?? []).filter((fn) => fn !== cb);
  }

  emit(type: string, payload: unknown) {
    const evt = new MessageEvent(type, { data: JSON.stringify(payload) });
    for (const cb of this.listeners[type] ?? []) {
      cb(evt);
    }
  }

  close() {
    this.closed = true;
    this.readyState = 2;
  }
}

function renderReportPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/session/sess-1/report"]}>
        <Routes>
          <Route path="/session/:id/report" element={<ReportPage user={TEST_USER} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ReportPage", () => {
  beforeEach(() => {
    MockEventSource.instances = [];
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("streams SSE progress while evaluating and renders Overview + Transcript & Critique tabs", async () => {
    const evaluatingSession = makeSession({
      status: "evaluating",
      overall_score: null,
      letter_grade: null,
      report: null,
    });
    const completedSession = makeSession();

    const getSpy = vi
      .spyOn(sessionsApi, "get")
      .mockResolvedValueOnce(evaluatingSession)
      .mockResolvedValueOnce(completedSession);

    renderReportPage();

    expect(await screen.findByTestId("evaluation-progress-card")).toBeTruthy();
    expect(MockEventSource.instances).toHaveLength(1);
    expect(MockEventSource.instances[0].url).toBe("/api/sessions/sess-1/evaluation-stream");

    MockEventSource.instances[0].emit("progress", {
      step: "rubric_grading",
      percent: 45,
      message: "Grading rubric pillars...",
    });
    expect(await screen.findByText("45%")).toBeTruthy();

    MockEventSource.instances[0].emit("complete", {
      session_id: "sess-1",
      overall_score: 84,
      letter_grade: "A-",
    });

    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledTimes(2);
    });

    const gradeHeader = await screen.findByTestId("report-grade-header");
    expect(gradeHeader.textContent).toContain("A-");
    expect(gradeHeader.textContent).toContain("84/100");
    expect(screen.getByText("Technical Accuracy")).toBeTruthy();
    expect(screen.getByText("Failover Topology")).toBeTruthy();
    expect(screen.getByText("Closing Questions")).toBeTruthy();

    // Switch to Transcript & Critique tab
    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    expect(screen.getByText("singleflight coalescing and cut latency to 85ms")).toBeTruthy();

    const qCard = screen.getByTestId("question-critique-0");
    expect(qCard.textContent).toContain("1 Smart Clarification");
    expect(qCard.textContent).toContain("HIGH Confidence");
    expect(qCard.textContent).toContain("Scoped stale-read tolerance first");

    // Toggle Rewrite in Your Voice
    expect(screen.queryByText(/After confirming a 5-second stale tolerance/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Rewrite in Your Voice/i }));
    expect(screen.getByText(/After confirming a 5-second stale tolerance/i)).toBeTruthy();
  });

  it("renders Retry Evaluation banner when status is failed and invokes retryEvaluation", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(
      makeSession({ status: "failed", overall_score: null, letter_grade: null, report: null }),
    );
    const retrySpy = vi
      .spyOn(sessionsApi, "retryEvaluation")
      .mockResolvedValue({ status: "evaluating" });

    renderReportPage();

    const retryBtn = await screen.findByRole("button", { name: /Retry Evaluation/i });
    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(retrySpy).toHaveBeenCalledWith("sess-1");
    });
  });

  it("renders empty-report notice on 0-attempted partial session without opening EventSource", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(
      makeSession({
        status: "partial",
        attempted_core_questions: 0,
        overall_score: null,
        letter_grade: null,
        report: null,
      }),
    );

    renderReportPage();

    expect(await screen.findByText(/Partial · 0 Core Questions Attempted/i)).toBeTruthy();
    expect(MockEventSource.instances).toHaveLength(0);
  });
});
