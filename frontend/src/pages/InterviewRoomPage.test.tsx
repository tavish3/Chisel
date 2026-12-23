// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, sessionsApi } from "../lib/api";
import * as vadModule from "../lib/audio/vadController";
import type { SessionDetailResponse, User } from "../lib/types";
import { useInterviewStore } from "../stores/interviewStore";
import { InterviewRoomPage } from "./InterviewRoomPage";

const TEST_USER: User = {
  id: "user-room",
  email: "room@studio.local",
  display_name: "Alex Candidate",
};

function makeInProgressSession(
  overrides: Partial<SessionDetailResponse> = {},
): SessionDetailResponse {
  return {
    id: "sess-closing",
    parent_session_id: null,
    retake_type: null,
    preset_id: null,
    target_role: "Backend Engineer",
    title: "Backend Engineer — Closing Test",
    status: "in_progress",
    modality: "text",
    eval_mode: "coach",
    round_type: "technical",
    persona: "friendly_peer",
    company_style: "none",
    candidate_level: "mid",
    target_level: "senior",
    stretch_role_coaching: true,
    adaptive_difficulty: false,
    current_difficulty_level: 3,
    current_phase: "closing",
    current_question_index: -1,
    length_preset: "sprint_10m",
    time_limit_sec: null,
    think_time_sec: 6,
    warmup_enabled: false,
    topic: "Distributed Queues",
    jd_text: null,
    custom_description: null,
    resume_id: null,
    context_brief: null,
    question_plan: [
      {
        index: 0,
        question: "Walk through dead-letter queues.",
        competency: "Reliability",
        target_depth: 3,
      },
    ],
    attempted_core_questions: 1,
    hints_used_count: 0,
    overall_score: null,
    letter_grade: null,
    created_at: "2026-12-18T00:00:00Z",
    evaluating_started_at: null,
    completed_at: null,
    turns: [
      {
        id: "t-0",
        turn_index: 0,
        phase: "core",
        question_index: 0,
        speaker: "interviewer",
        action_type: "question",
        transcript: "Walk through dead-letter queues.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-18T00:01:00Z",
      },
      {
        id: "t-1",
        turn_index: 1,
        phase: "core",
        question_index: 0,
        speaker: "candidate",
        action_type: "answer",
        transcript: "We quarantine poison pills after 5 retries.",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-18T00:02:00Z",
      },
      {
        id: "t-2",
        turn_index: 2,
        phase: "closing",
        question_index: -1,
        speaker: "interviewer",
        action_type: "question",
        transcript: "We have time for one last question—what would you like to ask us?",
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: null,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: "2026-12-18T00:03:00Z",
      },
    ],
    report: null,
    ...overrides,
  };
}

function renderRoom(sessionId = "sess-closing") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/session/${sessionId}`]}>
        <Routes>
          <Route path="/session/:id" element={<InterviewRoomPage user={TEST_USER} />} />
          <Route
            path="/session/:id/report"
            element={<div data-testid="report-destination">Report Screen</div>}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("InterviewRoomPage completion UX", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
    useInterviewStore.getState().reset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useInterviewStore.getState().reset();
  });

  it("keeps the candidate in the room after the final closing reply, hides input controls, and navigates on Grade & View Report", async () => {
    const closingReplyText =
      "Great question—our platform team ships small PRs behind feature flags with weekly error-budget reviews. Thanks for chatting with us today!";

    const initial = makeInProgressSession();
    const afterClosing = makeInProgressSession({
      status: "evaluating",
      current_phase: "finished",
      current_question_index: -1,
      turns: [
        ...initial.turns,
        {
          id: "t-3",
          turn_index: 3,
          phase: "closing",
          question_index: -1,
          speaker: "candidate",
          action_type: "answer",
          transcript: "How do you balance shipping speed with reliability?",
          word_timestamps: null,
          audio_path: null,
          duration_sec: null,
          scratchpad_snapshot: null,
          timed_out: false,
          clarification_quality: null,
          coach_feedback: null,
          created_at: "2026-12-18T00:04:00Z",
        },
        {
          id: "t-4",
          turn_index: 4,
          phase: "closing",
          question_index: -1,
          speaker: "interviewer",
          action_type: "question",
          transcript: closingReplyText,
          word_timestamps: null,
          audio_path: null,
          duration_sec: null,
          scratchpad_snapshot: null,
          timed_out: false,
          clarification_quality: null,
          coach_feedback: null,
          created_at: "2026-12-18T00:04:05Z",
        },
      ],
    });

    const getSpy = vi
      .spyOn(sessionsApi, "get")
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce(afterClosing);

    vi.spyOn(sessionsApi, "turnStream").mockImplementation(async (_sid, _formData, handlers) => {
      handlers.onInterviewerText?.({
        turn_index: 4,
        text: closingReplyText,
        phase: "closing",
        question_index: -1,
        is_probe: false,
      });
      handlers.onSessionEnded?.({ status: "evaluating", has_report: true });
      handlers.onDone?.({
        current_phase: "finished",
        current_question_index: -1,
        difficulty_level: 3,
      });
    });

    renderRoom();

    const composer = await screen.findByPlaceholderText(/Type your response/i);
    fireEvent.change(composer, {
      target: { value: "How do you balance shipping speed with reliability?" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send Answer/i }));

    // Final AI closing reply must be visible and UI must NOT auto-jump to /report
    expect(await screen.findByText(closingReplyText)).toBeTruthy();
    expect(screen.queryByTestId("report-destination")).toBeNull();
    expect(screen.getByTestId("interview-finished-panel")).toBeTruthy();

    // Textarea and turn-input action buttons must disappear
    expect(screen.queryByPlaceholderText(/Type your response/i)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Send Answer$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Rephrase$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Hint \/ Nudge$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Pause$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^End Early$/i })).toBeNull();

    // Clicking "Grade & View Report" navigates to the report screen
    const cta = screen.getByRole("button", { name: /Grade & View Report/i });
    fireEvent.click(cta);
    expect(await screen.findByTestId("report-destination")).toBeTruthy();
    expect(getSpy).toHaveBeenCalledTimes(2);
  });

  it("navigates directly to the report when the user explicitly confirms End Early", async () => {
    vi.spyOn(sessionsApi, "get").mockResolvedValue(makeInProgressSession());
    vi.spyOn(sessionsApi, "turnStream").mockImplementation(async (_sid, _formData, handlers) => {
      handlers.onSessionEnded?.({ status: "evaluating", has_report: true });
      handlers.onDone?.({
        current_phase: "finished",
        current_question_index: -1,
        difficulty_level: 3,
      });
    });

    renderRoom();

    const endEarlyBtn = await screen.findByRole("button", { name: /^End Early$/i });
    fireEvent.click(endEarlyBtn);
    fireEvent.click(screen.getByRole("button", { name: /^Confirm End Early$/i }));

    await waitFor(() => {
      expect(screen.getByTestId("report-destination")).toBeTruthy();
    });
  });

  it("shows View Session Summary when interview ends with has_report=false without auto-redirecting", async () => {
    const initial = makeInProgressSession({ attempted_core_questions: 0 });
    const partialAfter = makeInProgressSession({
      status: "partial",
      current_phase: "finished",
      current_question_index: -1,
      attempted_core_questions: 0,
    });

    vi.spyOn(sessionsApi, "get")
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce(partialAfter);

    vi.spyOn(sessionsApi, "turnStream").mockImplementation(async (_sid, _formData, handlers) => {
      handlers.onInterviewerText?.({
        turn_index: 4,
        text: "Thanks for stopping by—reach out anytime if you want to run through core questions later.",
        phase: "closing",
        question_index: -1,
        is_probe: false,
      });
      handlers.onSessionEnded?.({ status: "partial", has_report: false });
      handlers.onDone?.({
        current_phase: "finished",
        current_question_index: -1,
        difficulty_level: 3,
      });
    });

    renderRoom();

    const composer = await screen.findByPlaceholderText(/Type your response/i);
    fireEvent.change(composer, { target: { value: "No further questions." } });
    fireEvent.click(screen.getByRole("button", { name: /Send Answer/i }));

    expect(
      await screen.findByText(/Thanks for stopping by—reach out anytime/i),
    ).toBeTruthy();
    expect(screen.queryByTestId("report-destination")).toBeNull();
    const summaryBtn = screen.getByRole("button", { name: /^View Session Summary$/i });
    fireEvent.click(summaryBtn);
    expect(await screen.findByTestId("report-destination")).toBeTruthy();
  });

  it("replaces Done Speaking, Rephrase, and Hint in Voice Mode with Grade & View Report on natural finish", async () => {
    const setMuted = vi.fn().mockResolvedValue(undefined);
    const destroy = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(vadModule, "createVadController").mockResolvedValue({
      stream: {} as MediaStream,
      setMuted,
      destroy,
    });

    const initialVoice = makeInProgressSession({ modality: "voice" });
    const finishedVoice = makeInProgressSession({
      modality: "voice",
      status: "evaluating",
      current_phase: "finished",
      current_question_index: -1,
      turns: [
        ...initialVoice.turns,
        {
          id: "t-3",
          turn_index: 3,
          phase: "closing",
          question_index: -1,
          speaker: "interviewer",
          action_type: "question",
          transcript: "Glad we could answer your team culture question—have a wonderful day!",
          word_timestamps: null,
          audio_path: null,
          duration_sec: null,
          scratchpad_snapshot: null,
          timed_out: false,
          clarification_quality: null,
          coach_feedback: null,
          created_at: "2026-12-18T00:04:05Z",
        },
      ],
    });

    vi.spyOn(sessionsApi, "get")
      .mockResolvedValueOnce(initialVoice)
      .mockResolvedValueOnce(finishedVoice);

    vi.spyOn(sessionsApi, "turnStream").mockImplementation(async (_sid, _formData, handlers) => {
      handlers.onInterviewerText?.({
        turn_index: 3,
        text: "Glad we could answer your team culture question—have a wonderful day!",
        phase: "closing",
        question_index: -1,
        is_probe: false,
      });
      handlers.onTtsFallback?.({ reason: "rate_limited", enable_captions: true });
      handlers.onSessionEnded?.({ status: "evaluating", has_report: true });
      handlers.onDone?.({
        current_phase: "finished",
        current_question_index: -1,
        difficulty_level: 3,
      });
    });

    renderRoom();

    const doneSpeakingBtn = await screen.findByRole("button", { name: /^Done Speaking$/i });
    await waitFor(() => expect((doneSpeakingBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(doneSpeakingBtn);

    expect(await screen.findByTestId("interview-finished-panel")).toBeTruthy();
    expect(screen.queryByTestId("report-destination")).toBeNull();
    expect(
      screen.getByText(/Glad we could answer your team culture question—have a wonderful day!/i),
    ).toBeTruthy();

    expect(screen.queryByRole("button", { name: /^Done Speaking$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Rephrase$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Hint \/ Nudge$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Pause$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^End Early$/i })).toBeNull();
    expect(screen.queryByText("TTS")).toBeNull();
    expect(screen.queryByText("IDLE")).toBeNull();
    expect(screen.getByText("Complete")).toBeTruthy();
    expect(screen.getByText("Interview finished")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Grade & View Report/i }));
    expect(await screen.findByTestId("report-destination")).toBeTruthy();
  });

  it("preserves error alert and re-arms Voice listening when Done Speaking receives silent 422 error", async () => {
    const setMuted = vi.fn().mockResolvedValue(undefined);
    const destroy = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(vadModule, "createVadController").mockResolvedValue({
      stream: {} as MediaStream,
      setMuted,
      destroy,
    });

    const initialVoice = makeInProgressSession({ modality: "voice" });
    vi.spyOn(sessionsApi, "get").mockResolvedValue(initialVoice);
    vi.spyOn(sessionsApi, "turnStream").mockRejectedValueOnce(
      new ApiError(
        422,
        "No speech was detected in your recording. Please speak your answer before clicking Done Speaking.",
      ),
    );

    renderRoom();

    const doneSpeakingBtn = await screen.findByRole("button", { name: /^Done Speaking$/i });
    await waitFor(() => expect((doneSpeakingBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(doneSpeakingBtn);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("No speech was detected in your recording.");
    await waitFor(() => expect((doneSpeakingBtn as HTMLButtonElement).disabled).toBe(false));
  });

  it("keeps Done Speaking disabled when microphone permission is unavailable", async () => {
    vi.spyOn(vadModule, "createVadController").mockRejectedValue(
      new vadModule.MicPermissionDeniedError("Microphone access was blocked."),
    );

    const initialVoice = makeInProgressSession({ modality: "voice" });
    vi.spyOn(sessionsApi, "get").mockResolvedValue(initialVoice);

    renderRoom();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Microphone access was blocked.");
    const doneSpeakingBtn = screen.getByRole("button", { name: /^Done Speaking$/i });
    expect((doneSpeakingBtn as HTMLButtonElement).disabled).toBe(true);
  });

  it("removes internal Hide button from ShareableScratchpad and submits shared scratchpad_snapshot", async () => {
    const initial = makeInProgressSession();
    vi.spyOn(sessionsApi, "get").mockResolvedValue(initial);
    let capturedForm: FormData | null = null;
    vi.spyOn(sessionsApi, "turnStream").mockImplementation(async (_sid, formData, handlers) => {
      capturedForm = formData;
      handlers.onInterviewerText?.({
        turn_index: 3,
        text: "Nice schema! Why index user_id?",
        phase: "core",
        question_index: 0,
        is_probe: true,
      });
      handlers.onDone?.({
        current_phase: "core",
        current_question_index: 0,
        difficulty_level: 3,
      });
    });

    renderRoom();

    const openScratchpadBtn = await screen.findByRole("button", { name: /^Scratchpad$/i });
    fireEvent.click(openScratchpadBtn);

    expect(screen.getByRole("button", { name: /^Hide Scratchpad$/i })).toBeTruthy();
    const aside = screen.getByLabelText("Interview Scratchpad");
    expect(within(aside).queryByRole("button", { name: /^Hide$/i })).toBeNull();

    expect(within(aside).queryByText(/Private notes|Shared with interviewer/i)).toBeNull();
    const shareToggle = within(aside).getByRole("switch", { name: /Share with Interviewer/i });
    expect(shareToggle.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(shareToggle);
    expect(shareToggle.getAttribute("aria-checked")).toBe("true");

    useInterviewStore.getState().setScratchpadText("CREATE INDEX idx_users ON events(user_id);");

    const sendBtn = screen.getByRole("button", { name: /^Send Answer$/i });
    await waitFor(() => expect((sendBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(sendBtn);

    await waitFor(() => expect(capturedForm).not.toBeNull());
    expect(capturedForm!.get("action_type")).toBe("answer");
    expect(capturedForm!.get("scratchpad_snapshot")).toBe(
      "CREATE INDEX idx_users ON events(user_id);",
    );
  });

  it("shows Retry Start and avoids Question 1 of 1 flash when /start fails", async () => {
    const setupSession = makeInProgressSession({
      id: "sess-start-fail",
      status: "setup",
      current_phase: "core",
      current_question_index: 0,
      question_plan: [],
      turns: [],
    });
    const startedSession = makeInProgressSession({
      id: "sess-start-fail",
      status: "in_progress",
      current_phase: "core",
      current_question_index: 0,
    });

    vi.spyOn(sessionsApi, "get")
      .mockResolvedValueOnce(setupSession)
      .mockResolvedValueOnce(startedSession);

    const startSpy = vi
      .spyOn(sessionsApi, "startStream")
      .mockRejectedValueOnce(
        new ApiError(503, "The AI service is temporarily unavailable while planning your interview."),
      )
      .mockImplementationOnce(async (_sid, handlers) => {
        handlers.onInterviewerText?.({
          turn_index: 0,
          text: "Walk through dead-letter queues.",
          phase: "core",
          question_index: 0,
          is_probe: false,
        });
        handlers.onDone?.({
          current_phase: "core",
          current_question_index: 0,
          difficulty_level: 3,
        });
      });

    renderRoom("sess-start-fail");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("temporarily unavailable");
    expect(screen.queryByText("Question 1 of 1")).toBeNull();
    expect(screen.getByText("Not Started")).toBeTruthy();

    fireEvent.click(within(alert).getByRole("button", { name: /^Retry Start$/i }));
    expect(await screen.findByText("Walk through dead-letter queues.")).toBeTruthy();
    expect(startSpy).toHaveBeenCalledTimes(2);
  });

  it("capitalizes candidate Answer badge and avoids duplicating persisted Coach Note banner", async () => {
    const withCoachFeedback = makeInProgressSession({
      turns: [
        {
          id: "t-0",
          turn_index: 0,
          phase: "core",
          question_index: 0,
          speaker: "interviewer",
          action_type: "question",
          transcript: "Explain backpressure.",
          word_timestamps: null,
          audio_path: null,
          duration_sec: null,
          scratchpad_snapshot: null,
          timed_out: false,
          clarification_quality: null,
          coach_feedback: null,
          created_at: "2026-12-18T00:01:00Z",
        },
        {
          id: "t-1",
          turn_index: 1,
          phase: "core",
          question_index: 0,
          speaker: "candidate",
          action_type: "answer",
          transcript: "We apply bounded queues.",
          word_timestamps: null,
          audio_path: null,
          duration_sec: null,
          scratchpad_snapshot: null,
          timed_out: false,
          clarification_quality: null,
          coach_feedback: "Good framing; add a concrete drop policy.",
          created_at: "2026-12-18T00:02:00Z",
        },
      ],
    });
    vi.spyOn(sessionsApi, "get").mockResolvedValue(withCoachFeedback);

    renderRoom();

    expect(await screen.findByText("Answer")).toBeTruthy();
    expect(screen.queryByText("answer")).toBeNull();
    expect(screen.getByText("Good framing; add a concrete drop policy.")).toBeTruthy();
    expect(screen.queryByText(/Latest Coach Feedback:/i)).toBeNull();
  });

  it("renders calm Preparing state in Voice Mode while /start is in flight", async () => {
    let resolveStart: (() => void) | undefined;
    vi.spyOn(vadModule, "createVadController").mockResolvedValue({
      stream: {} as MediaStream,
      setMuted: vi.fn().mockResolvedValue(undefined),
      destroy: vi.fn().mockResolvedValue(undefined),
    });
    vi.spyOn(sessionsApi, "get").mockResolvedValue(
      makeInProgressSession({
        id: "sess-voice-prep",
        status: "setup",
        modality: "voice",
        time_limit_sec: 120,
        question_plan: [],
        turns: [],
      }),
    );
    vi.spyOn(sessionsApi, "startStream").mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolveStart = resolve;
        }),
    );

    renderRoom("sess-voice-prep");

    expect(await screen.findByRole("img", { name: /Acoustic ring: Preparing/i })).toBeTruthy();
    expect(screen.queryByText(/Interviewer Speaking/i)).toBeNull();
    expect(screen.queryByTestId("voice-timer-display")).toBeNull();

    (resolveStart as (() => void) | undefined)?.();
  });
});
