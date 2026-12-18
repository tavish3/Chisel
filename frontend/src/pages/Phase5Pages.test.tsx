// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
      <div style={{ width: 640, height: 240 }}>{children}</div>
    ),
  };
});

import { BoundedTagRows, computeBoundedRows } from "../components/ui/BoundedTagRows";
import { analyticsApi, checklistApi, sessionsApi, storiesApi } from "../lib/api";
import type { SessionDetailResponse, SessionSummary, User } from "../lib/types";
import { HistoryPage } from "./HistoryPage";
import { ReportPage } from "./ReportPage";
import { StoryBankPage } from "./StoryBankPage";
import { TrendsPage } from "./TrendsPage";

const TEST_USER: User = {
  id: "user-p5",
  email: "phase5@studio.local",
  display_name: "Phase 5 Tester",
  is_demo: false,
};

function makeSessionSummary(overrides: Partial<SessionSummary> = {}): SessionSummary {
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
    persona: "bar_raiser",
    company_style: "none",
    candidate_level: "mid",
    target_level: "senior",
    length_preset: "sprint_10m",
    attempted_core_questions: 2,
    overall_score: 82,
    letter_grade: "B+",
    created_at: "2026-12-16T10:00:00Z",
    completed_at: "2026-12-16T10:15:00Z",
    ...overrides,
  };
}

function makeReportSession(overrides: Partial<SessionDetailResponse> = {}): SessionDetailResponse {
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
    persona: "bar_raiser",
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
    warmup_enabled: false,
    topic: "Caching",
    jd_text: null,
    custom_description: null,
    resume_id: null,
    context_brief: null,
    question_plan: [
      { index: 0, question: "Explain Redis eviction.", competency: "Depth", target_depth: 4 },
    ],
    attempted_core_questions: 1,
    hints_used_count: 0,
    overall_score: 86,
    letter_grade: "A-",
    created_at: "2026-12-16T10:00:00Z",
    evaluating_started_at: "2026-12-16T10:10:00Z",
    completed_at: "2026-12-16T10:12:00Z",
    turns: [
      {
        id: "turn-cand-1",
        turn_index: 1,
        phase: "core",
        question_index: 0,
        speaker: "candidate",
        action_type: "answer",
        transcript: "We switched to allkeys-lru and reduced cache evictions by 40%.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-16T10:02:00Z",
      },
    ],
    report: {
      id: "rep-1",
      session_id: "sess-1",
      rubric_scores: [
        { pillar: "Technical Accuracy", score: 8.6, rationale: "Strong." },
        { pillar: "Architectural Depth", score: 8.6, rationale: "Deep." },
        { pillar: "Trade-off Analysis", score: 8.6, rationale: "Clear." },
        { pillar: "Edge Cases & Reliability", score: 8.6, rationale: "Solid." },
        { pillar: "Communication Clarity", score: 8.6, rationale: "Crisp." },
      ],
      question_evaluations: [
        {
          question_index: 0,
          question_text: "Explain Redis eviction.",
          score: 7.4,
          evidence_quote: "reduced cache evictions by 40%",
          whats_good: "Concrete metric.",
          whats_missing: "LFU comparison.",
          how_to_improve: "Contrast LFU vs LRU memory overhead.",
          confidence: "high",
          confidence_reason: "Direct response.",
          timed_out: false,
          timeout_diagnosis: null,
          own_voice_rewrite: "Tightened answer.",
        },
      ],
      annotated_transcript: [],
      red_flags: [],
      areas_of_improvement: [],
      voice_delivery_metrics: null,
      closing_questions_grade: null,
      retake_comparison: null,
      created_at: "2026-12-16T10:12:00Z",
    },
    ...overrides,
  };
}

function renderWithRoute(initialPath: string, element: React.ReactNode, routePath: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <Routes>
          <Route path={routePath} element={element} />
          <Route path="/session/:id" element={<div>Session Room Target</div>} />
          <Route path="/stories" element={<div>Story Bank Target</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Phase 5 Frontend Pages", () => {
  let scrollToSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    scrollToSpy = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("HistoryPage filters sessions, deduplicates case-variant roles, and confirms deletion", async () => {
    const listSpy = vi.spyOn(sessionsApi, "list").mockResolvedValue({
      items: [
        makeSessionSummary({ id: "sess-arch-1", title: "Backend Engineer — Technical" }),
        makeSessionSummary({
          id: "sess-val-1",
          target_role: "VALORANT Duelist",
          title: "Valorant Pro",
        }),
        makeSessionSummary({
          id: "sess-val-2",
          target_role: "Valorant Duelist",
          title: "Valorant Team",
        }),
      ],
      total: 3,
    });
    const removeSpy = vi.spyOn(sessionsApi, "remove").mockResolvedValue(undefined);

    renderWithRoute("/history", <HistoryPage user={TEST_USER} />, "/history");

    expect(await screen.findByTestId("history-row-sess-arch-1")).toBeTruthy();

    const roleSelect = screen.getByLabelText(/Filter by role/i) as HTMLSelectElement;
    const roleOptions = Array.from(roleSelect.options).map((o) => o.value);
    expect(roleOptions).toEqual(["", "Backend Engineer", "Valorant Duelist"]);
    expect(listSpy).toHaveBeenCalledWith(expect.objectContaining({ limit: 10, page: 1 }));

    fireEvent.change(screen.getByLabelText(/Filter by eval mode/i), {
      target: { value: "exam" },
    });
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(expect.objectContaining({ eval_mode: "exam" }));
    });

    const row = await screen.findByTestId("history-row-sess-arch-1");
    fireEvent.click(within(row).getByRole("button", { name: /^Delete$/i }));
    fireEvent.click(screen.getByRole("button", { name: /^Confirm$/i }));

    await waitFor(() => {
      expect(removeSpy).toHaveBeenCalledWith("sess-arch-1");
    });
  });

  it("TrendsPage enforces Exam/Coach segregation, round-type pillar prompt, readiness, and checklist", async () => {
    vi.spyOn(sessionsApi, "list").mockResolvedValue({
      items: [makeSessionSummary()],
      total: 1,
    });
    vi.spyOn(analyticsApi, "readiness").mockResolvedValue({
      readiness_score: 84,
      exam_session_count: 3,
      trend_direction: "improving",
    });
    const trendsSpy = vi.spyOn(analyticsApi, "trends").mockResolvedValue({
      points: [
        {
          date: "2026-12-16T10:00:00Z",
          session_id: "sess-1",
          round_type: "technical",
          overall_score: 82,
          pillar_scores: { "Technical Accuracy": 8.2 },
          wpm: 142,
          fillers_per_min: 1.5,
        },
      ],
    });
    vi.spyOn(checklistApi, "list").mockResolvedValue([
      {
        id: "chk-1",
        source_session_id: "sess-1",
        target_role: "Backend Engineer",
        topic: "Caching",
        action_item: "Review LRU vs LFU eviction trade-offs.",
        is_completed: false,
        created_at: "2026-12-16T10:12:00Z",
      },
    ]);
    const patchChecklistSpy = vi.spyOn(checklistApi, "update").mockResolvedValue({
      id: "chk-1",
      source_session_id: "sess-1",
      target_role: "Backend Engineer",
      topic: "Caching",
      action_item: "Review LRU vs LFU eviction trade-offs.",
      is_completed: true,
      created_at: "2026-12-16T10:12:00Z",
    });

    renderWithRoute("/trends", <TrendsPage user={TEST_USER} />, "/trends");

    await waitFor(() => {
      expect(screen.getByTestId("readiness-score-value").textContent).toBe("84");
    });
    expect(screen.getByTestId("readiness-trend-badge").textContent).toBe("Improving");

    // Pillar chart explains round_type is required when unset
    expect(screen.getByTestId("pillar-trends-card").textContent).toContain(
      "select a specific round above",
    );

    // Selecting round_type enables pillar trends request
    fireEvent.change(screen.getByLabelText(/Filter trends by round type/i), {
      target: { value: "technical" },
    });
    await waitFor(() => {
      expect(trendsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ eval_mode: "exam", round_type: "technical" }),
      );
    });

    // Switch to Coach Mode
    fireEvent.click(screen.getByRole("button", { name: /Coach Mode/i }));
    await waitFor(() => {
      expect(trendsSpy).toHaveBeenCalledWith(expect.objectContaining({ eval_mode: "coach" }));
    });

    // Toggle checklist item
    const checkbox = screen.getByRole("checkbox");
    fireEvent.click(checkbox);
    await waitFor(() => {
      expect(patchChecklistSpy).toHaveBeenCalledWith("chk-1", true);
    });
  });

  it("paginates StoryBankPage at 5/page, TrendsPage checklist at 10/page, and HistoryPage at 10/page", async () => {
    vi.spyOn(sessionsApi, "list").mockResolvedValue({
      items: [makeSessionSummary({ id: "sess-p1" })],
      total: 12,
    });
    vi.spyOn(analyticsApi, "readiness").mockResolvedValue({
      readiness_score: 80,
      exam_session_count: 1,
      trend_direction: "insufficient_data",
    });
    vi.spyOn(analyticsApi, "trends").mockResolvedValue({ points: [] });
    vi.spyOn(checklistApi, "list").mockResolvedValue(
      Array.from({ length: 11 }, (_, idx) => ({
        id: `chk-${idx + 1}`,
        source_session_id: "sess-1",
        target_role: "Backend Engineer",
        topic: `Topic ${idx + 1}`,
        action_item: `Action ${idx + 1}`,
        is_completed: false,
        created_at: "2026-12-16T10:00:00Z",
      })),
    );
    vi.spyOn(storiesApi, "list").mockResolvedValue(
      Array.from({ length: 6 }, (_, idx) => ({
        id: `st-${idx + 1}`,
        source_turn_id: null,
        title: `Story ${idx + 1}`,
        situation: "S",
        task: "T",
        action: "A",
        result: "R",
        tags: ["ownership"],
        created_at: "2026-12-16T10:00:00Z",
        updated_at: "2026-12-16T10:00:00Z",
      })),
    );

    // 1. HistoryPage uses 10/page (12 total -> 2 pages)
    renderWithRoute("/history", <HistoryPage user={TEST_USER} />, "/history");
    expect(await screen.findByText(/Page 1 of 2/i)).toBeTruthy();
    expect(scrollToSpy).not.toHaveBeenCalled();
    cleanup();

    // 2. StoryBankPage uses 5/page (6 stories -> 5 on page 1, 1 on page 2) + scrolls on Next/Prev
    renderWithRoute("/stories", <StoryBankPage user={TEST_USER} />, "/stories");
    expect(await screen.findByTestId("story-card-st-1")).toBeTruthy();
    expect(screen.queryByTestId("story-card-st-6")).toBeNull();
    expect(scrollToSpy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    expect(await screen.findByTestId("story-card-st-6")).toBeTruthy();
    expect(screen.queryByTestId("story-card-st-1")).toBeNull();
    expect(scrollToSpy).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /^Previous$/i }));
    expect(await screen.findByTestId("story-card-st-1")).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(2);
    cleanup();

    // 3. TrendsPage Role Study Checklist uses 10/page (11 items -> 10 on page 1, 1 on page 2) + scrolls
    scrollToSpy.mockClear();
    renderWithRoute("/trends", <TrendsPage user={TEST_USER} />, "/trends");
    expect(await screen.findByTestId("checklist-item-chk-1")).toBeTruthy();
    expect(screen.queryByTestId("checklist-item-chk-11")).toBeNull();
    expect(scrollToSpy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    expect(await screen.findByTestId("checklist-item-chk-11")).toBeTruthy();
    expect(screen.queryByTestId("checklist-item-chk-1")).toBeNull();
    expect(scrollToSpy).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /^Previous$/i }));
    expect(await screen.findByTestId("checklist-item-chk-1")).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(2);
  });

  it("HistoryPage advances cleanly across uncached pages without snapping to page 1 and scrolls to bottom after render", async () => {
    let totalCount = 21;
    let resolveDeferredPage2: ((val: { items: SessionSummary[]; total: number }) => void) | null =
      null;
    let resolveDeferredPage3: ((val: { items: SessionSummary[]; total: number }) => void) | null =
      null;

    const makePageItems = (page: number, count: number) =>
      Array.from({ length: count }, (_, idx) =>
        makeSessionSummary({
          id: `sess-p${page}-${idx + 1}`,
          title: `Session P${page}-${idx + 1}`,
        }),
      );

    vi.spyOn(sessionsApi, "list").mockImplementation((params) => {
      if (params?.limit === 100) {
        return Promise.resolve({
          items: [makeSessionSummary({ id: "sess-cat-1", target_role: "Backend Engineer" })],
          total: totalCount,
        });
      }
      const p = params?.page ?? 1;
      if (p === 1) {
        return Promise.resolve({ items: makePageItems(1, 10), total: totalCount });
      }
      if (p === 2) {
        return new Promise((resolve) => {
          resolveDeferredPage2 = resolve;
        });
      }
      return new Promise((resolve) => {
        resolveDeferredPage3 = resolve;
      });
    });
    vi.spyOn(sessionsApi, "remove").mockImplementation(async () => {
      totalCount = 20;
    });

    renderWithRoute("/history", <HistoryPage user={TEST_USER} />, "/history");

    expect(await screen.findByTestId("history-row-sess-p1-1")).toBeTruthy();
    expect(screen.getByText(/Page 1 of 3/i)).toBeTruthy();
    expect(scrollToSpy).not.toHaveBeenCalled();

    // First visit: click Next to uncached Page 2 (async pending) -> must NOT snap back to Page 1
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    await waitFor(() => {
      expect(resolveDeferredPage2).not.toBeNull();
    });
    expect(screen.getByText(/Page 2 of 3/i)).toBeTruthy();
    // Should not scroll before Page 2 rows have actually arrived
    expect(scrollToSpy).not.toHaveBeenCalled();

    resolveDeferredPage2!({ items: makePageItems(2, 10), total: totalCount });
    expect(await screen.findByTestId("history-row-sess-p2-1")).toBeTruthy();
    expect(screen.getByText(/Page 2 of 3/i)).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(1);

    // Click Next to uncached Page 3 -> must NOT reset to Page 1
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    await waitFor(() => {
      expect(resolveDeferredPage3).not.toBeNull();
    });
    expect(screen.getByText(/Page 3 of 3/i)).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(1);

    resolveDeferredPage3!({ items: makePageItems(3, 1), total: totalCount });
    expect(await screen.findByTestId("history-row-sess-p3-1")).toBeTruthy();
    expect(screen.getByText(/Page 3 of 3/i)).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(2);

    // Click Previous from shorter Page 3 back to cached Page 2 -> renders Page 2 and scrolls
    fireEvent.click(screen.getByRole("button", { name: /^Previous$/i }));
    expect(await screen.findByTestId("history-row-sess-p2-1")).toBeTruthy();
    expect(screen.getByText(/Page 2 of 3/i)).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(3);

    // Changing filter resets to Page 1 without scrolling to bottom
    fireEvent.change(screen.getByLabelText(/Filter by eval mode/i), {
      target: { value: "exam" },
    });
    expect(await screen.findByText(/Page 1 of 3/i)).toBeTruthy();
    expect(scrollToSpy).toHaveBeenCalledTimes(3);
  });

  it("HistoryPage clamps back cleanly when deleting the last item on the final page", async () => {
    let totalCount = 11;
    vi.spyOn(sessionsApi, "list").mockImplementation((params) => {
      if (params?.limit === 100) {
        return Promise.resolve({
          items: [makeSessionSummary({ id: "sess-cat-1" })],
          total: totalCount,
        });
      }
      const p = params?.page ?? 1;
      if (p === 1) {
        return Promise.resolve({
          items: Array.from({ length: 10 }, (_, idx) =>
            makeSessionSummary({ id: `sess-p1-${idx + 1}` }),
          ),
          total: totalCount,
        });
      }
      if (totalCount > 10) {
        return Promise.resolve({
          items: [makeSessionSummary({ id: "sess-p2-1", title: "Last Item" })],
          total: totalCount,
        });
      }
      return Promise.resolve({ items: [], total: totalCount });
    });
    vi.spyOn(sessionsApi, "remove").mockImplementation(async () => {
      totalCount = 10;
    });

    renderWithRoute("/history", <HistoryPage user={TEST_USER} />, "/history");

    expect(await screen.findByText(/Page 1 of 2/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));

    const lastRow = await screen.findByTestId("history-row-sess-p2-1");
    expect(screen.getByText(/Page 2 of 2/i)).toBeTruthy();

    fireEvent.click(within(lastRow).getByRole("button", { name: /^Delete$/i }));
    fireEvent.click(within(lastRow).getByRole("button", { name: /^Confirm$/i }));

    expect(await screen.findByTestId("history-row-sess-p1-1")).toBeTruthy();
    expect(screen.queryByText(/Page 2 of 2/i)).toBeNull();
  });

  it("StoryBankPage supports tag filtering and New Story creation", async () => {
    const listSpy = vi.spyOn(storiesApi, "list").mockResolvedValue([
      {
        id: "st-1",
        source_turn_id: null,
        title: "Database Shard Rebalance",
        situation: "Peak traffic saturated shard 1.",
        task: "Rebalance shards without downtime.",
        action: "Built dual-write cutover tool.",
        result: "Cut write latency by 45%.",
        tags: ["ownership", "scalability"],
        created_at: "2026-12-16T10:00:00Z",
        updated_at: "2026-12-16T10:00:00Z",
      },
    ]);
    const createSpy = vi.spyOn(storiesApi, "create").mockResolvedValue({
      id: "st-2",
      source_turn_id: null,
      title: "Conflict Resolution",
      situation: "API disagreement.",
      task: "Align teams.",
      action: "Ran RFC.",
      result: "Shipped on time.",
      tags: ["conflict"],
      created_at: "2026-12-16T10:05:00Z",
      updated_at: "2026-12-16T10:05:00Z",
    });

    renderWithRoute("/stories", <StoryBankPage user={TEST_USER} />, "/stories");

    expect(await screen.findByTestId("story-card-st-1")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "ownership" }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith({ tag: "ownership" });
    });

    fireEvent.click(screen.getByRole("button", { name: /\+ New Story/i }));
    fireEvent.change(screen.getByLabelText(/Story Title/i), {
      target: { value: "Conflict Resolution" },
    });
    fireEvent.change(screen.getByLabelText(/Situation/i), {
      target: { value: "API disagreement." },
    });
    fireEvent.change(screen.getByLabelText(/Task/i), { target: { value: "Align teams." } });
    fireEvent.change(screen.getByLabelText(/Action/i), { target: { value: "Ran RFC." } });
    fireEvent.change(screen.getByLabelText(/Result/i), { target: { value: "Shipped on time." } });
    fireEvent.change(screen.getByLabelText(/Tags/i), { target: { value: "conflict" } });

    fireEvent.click(screen.getByRole("button", { name: /Save Story/i }));
    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Conflict Resolution", tags: ["conflict"] }),
      );
    });
  });

  it("ReportPage hides Polish/Transfer on micro_drill, shows Drill Again <8.0, and saves turn to Story Bank", async () => {
    const drillSession = makeReportSession({
      retake_type: "micro_drill",
      parent_session_id: "sess-parent",
      report: {
        ...makeReportSession().report!,
        retake_comparison: {
          parent_session_id: "sess-parent",
          retake_type: "micro_drill",
          score_delta: 8,
          pillar_deltas: { "Technical Accuracy": 1.2 },
          improvements_verified: ["Quantified cache eviction reduction."],
          remaining_gaps: ["LFU vs LRU comparison."],
          verdict: "Meaningful improvement over parent attempt.",
        },
      },
    });

    vi.spyOn(sessionsApi, "get").mockResolvedValue(drillSession);
    const retakeSpy = vi.spyOn(sessionsApi, "retake").mockResolvedValue({
      session_id: "sess-drill-2",
      title: "Backend Engineer — Technical (Micro-Drill)",
      target_role: "Backend Engineer",
      status: "setup",
    });
    const storyCreateSpy = vi.spyOn(storiesApi, "create").mockResolvedValue({
      id: "st-auto",
      source_turn_id: "turn-cand-1",
      title: "Redis Eviction Fix",
      situation: "High eviction rate.",
      task: "Stabilize cache.",
      action: "Switched to allkeys-lru.",
      result: "40% fewer evictions.",
      tags: ["scalability"],
      created_at: "2026-12-16T10:15:00Z",
      updated_at: "2026-12-16T10:15:00Z",
    });
    const storiesListSpy = vi.spyOn(storiesApi, "list").mockResolvedValue([]);

    renderWithRoute(
      "/session/sess-1/report",
      <ReportPage user={TEST_USER} />,
      "/session/:id/report",
    );

    expect(await screen.findByTestId("retake-delta-pill")).toBeTruthy();
    expect(screen.getByTestId("retake-delta-pill").textContent).toContain("+8 pts vs Parent");
    expect(screen.queryByRole("button", { name: /Polish This Round/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Transfer Mode/i })).toBeNull();

    const drillAgainBtn = screen.getByTestId("drill-again-button");
    fireEvent.click(drillAgainBtn);
    await waitFor(() => {
      expect(retakeSpy).toHaveBeenCalledWith("sess-1", {
        retake_type: "micro_drill",
        question_indices: [0],
      });
    });

    // Re-render on report to test Save to Story Bank on Transcript & Critique tab
    cleanup();
    renderWithRoute(
      "/session/sess-1/report",
      <ReportPage user={TEST_USER} />,
      "/session/:id/report",
    );
    await screen.findByTestId("report-grade-header");
    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Save to Story Bank/i }));

    await waitFor(() => {
      expect(storyCreateSpy).toHaveBeenCalledWith({ source_turn_id: "turn-cand-1" });
    });
    expect(await screen.findByText(/Saved to Story Bank/i)).toBeTruthy();

    // Simulated reload: persisted stories list marks turn as already saved
    storiesListSpy.mockResolvedValue([
      {
        id: "st-auto",
        source_turn_id: "turn-cand-1",
        title: "Redis Eviction Fix",
        situation: "High eviction rate.",
        task: "Stabilize cache.",
        action: "Switched to allkeys-lru.",
        result: "40% fewer evictions.",
        tags: ["scalability"],
        created_at: "2026-12-16T10:15:00Z",
        updated_at: "2026-12-16T10:15:00Z",
      },
    ]);
    cleanup();
    renderWithRoute(
      "/session/sess-1/report",
      <ReportPage user={TEST_USER} />,
      "/session/:id/report",
    );
    await screen.findByTestId("report-grade-header");
    fireEvent.click(screen.getByRole("tab", { name: /Transcript & Critique/i }));
    expect(await screen.findByText(/Saved to Story Bank/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Save to Story Bank/i })).toBeNull();
  });

  it("ReportPage hides Drill Again when all micro_drill questions score >= 8.0", async () => {
    const masteredDrill = makeReportSession({
      retake_type: "micro_drill",
      parent_session_id: "sess-parent",
      overall_score: 90,
      letter_grade: "A",
      report: {
        ...makeReportSession().report!,
        question_evaluations: [
          {
            ...makeReportSession().report!.question_evaluations[0],
            score: 9.0,
          },
        ],
      },
    });

    vi.spyOn(sessionsApi, "get").mockResolvedValue(masteredDrill);

    renderWithRoute(
      "/session/sess-1/report",
      <ReportPage user={TEST_USER} />,
      "/session/:id/report",
    );

    expect(await screen.findByTestId("micro-drill-cleared-card")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Drill/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Polish/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Transfer/i })).toBeNull();
  });

  it("BoundedTagRows keeps <=3 rows wrapping naturally and locks >3 rows to 3 horizontal scrollbar-hidden rows", () => {
    // 10 items of width 90px in 420px (4 per row -> 3 rows) -> null (natural flex-wrap)
    expect(computeBoundedRows(Array(10).fill(90), 420, 8, 3)).toBeNull();

    // 18 items of width 90px in 420px (>3 rows) -> locked into 3 balanced horizontal rows
    const distributed = computeBoundedRows(Array(18).fill(90), 420, 8, 3);
    expect(distributed).not.toBeNull();
    expect(distributed).toHaveLength(3);
    expect(distributed!.flat().sort((a, b) => a - b)).toEqual(
      Array.from({ length: 18 }, (_, i) => i),
    );

    const tags = Array.from({ length: 18 }, (_, i) => `tag-${i + 1}`);
    const origClientWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
    const origGetBCR = HTMLElement.prototype.getBoundingClientRect;

    Object.defineProperty(HTMLElement.prototype, "clientWidth", {
      configurable: true,
      get() {
        return 320;
      },
    });
    HTMLElement.prototype.getBoundingClientRect = function () {
      return {
        width: 96,
        height: 28,
        top: 0,
        left: 0,
        right: 96,
        bottom: 28,
        x: 0,
        y: 0,
        toJSON: () => {},
      } as DOMRect;
    };

    try {
      render(
        <BoundedTagRows
          items={tags}
          getKey={(t) => t}
          maxRows={3}
          gapPx={8}
          testId="bounded-tags"
          renderItem={(t) => <button type="button">{t}</button>}
        />,
      );

      const container = screen.getByTestId("bounded-tags");
      expect(container.getAttribute("data-overflow-mode")).toBe("horizontal");
      expect(container.className).toContain("no-scrollbar");
      expect(container.className).toContain("overflow-x-auto");
      expect(screen.getByTestId("bounded-tags-row-0")).toBeTruthy();
      expect(screen.getByTestId("bounded-tags-row-1")).toBeTruthy();
      expect(screen.getByTestId("bounded-tags-row-2")).toBeTruthy();
      expect(screen.queryByTestId("bounded-tags-row-3")).toBeNull();
    } finally {
      if (origClientWidth) {
        Object.defineProperty(HTMLElement.prototype, "clientWidth", origClientWidth);
      }
      HTMLElement.prototype.getBoundingClientRect = origGetBCR;
    }
  });
});
