import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { ShareableScratchpad } from "../components/scratchpad/ShareableScratchpad";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent } from "../components/ui/card";
import { cn } from "../components/ui/utils";
import { ApiError, sessionsApi } from "../lib/api";
import type { SessionTurnItem, TurnActionType, User } from "../lib/types";
import { useInterviewStore } from "../stores/interviewStore";

interface PageProps {
  user: User;
}

const PERSONA_NAMES: Record<string, string> = {
  friendly_peer: "Friendly Peer",
  skeptical_hiring_manager: "Skeptical Hiring Manager",
  startup_founder: "Startup Founder",
  bar_raiser: "Bar Raiser",
};

const ACTION_BADGE_LABELS: Record<string, string> = {
  question: "Question",
  probe: "Follow-Up Probe",
  clarify: "Clarification",
  hint: "Coach Hint",
  rephrase: "Rephrased",
  timeout_transition: "Time Transition",
};

export function InterviewRoomPage({ user }: PageProps) {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const {
    session,
    turns,
    phase,
    currentQuestionIndex,
    currentDifficultyLevel,
    latestCoachFeedback,
    scratchpadText,
    scratchpadShared,
    scratchpadOpen,
    isStarting,
    isStreaming,
    error,
    initFromSession,
    appendTurn,
    setProgress,
    setCoachFeedback,
    setSessionStatus,
    setScratchpadText,
    setScratchpadShared,
    setScratchpadOpen,
    setStarting,
    setStreaming,
    setError,
  } = useInterviewStore();

  const [draft, setDraft] = useState("");
  const [loadingRoom, setLoadingRoom] = useState(true);
  const [confirmEndEarly, setConfirmEndEarly] = useState(false);

  const startedSessionRef = useRef<string | null>(null);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);
  const nextLocalTurnIndexRef = useRef(0);

  useEffect(() => {
    nextLocalTurnIndexRef.current = turns.length;
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoadingRoom(true);
    setError(null);

    sessionsApi
      .get(id)
      .then(async (detail) => {
        if (!active) return;
        initFromSession(detail);
        setLoadingRoom(false);

        if (
          detail.status === "evaluating" ||
          detail.status === "completed" ||
          detail.status === "partial" ||
          detail.status === "failed"
        ) {
          navigate(`/session/${id}/report`, { replace: true });
          return;
        }

        if (detail.status === "setup" && startedSessionRef.current !== id) {
          startedSessionRef.current = id;
          setStarting(true);
          try {
            await sessionsApi.startStream(id, {
              onInterviewerText: (ev) => {
                const newTurn: SessionTurnItem = {
                  id: `local-${ev.turn_index}`,
                  turn_index: ev.turn_index,
                  phase: ev.phase,
                  question_index: ev.question_index,
                  speaker: "interviewer",
                  action_type: ev.is_probe ? "probe" : "question",
                  transcript: ev.text,
                  word_timestamps: null,
                  audio_path: null,
                  duration_sec: null,
                  scratchpad_snapshot: null,
                  timed_out: false,
                  clarification_quality: null,
                  coach_feedback: null,
                  created_at: new Date().toISOString(),
                };
                appendTurn(newTurn);
                setSessionStatus("in_progress");
              },
              onDone: (ev) => {
                setProgress(ev.current_phase, ev.current_question_index, ev.difficulty_level);
              },
            });
            const refreshed = await sessionsApi.get(id);
            if (active) {
              initFromSession(refreshed);
            }
          } catch (err) {
            if (active) {
              setError(err instanceof ApiError ? err.message : "Failed to start interview.");
            }
          } finally {
            if (active) {
              setStarting(false);
            }
          }
        }
      })
      .catch((err) => {
        if (!active) return;
        setLoadingRoom(false);
        setError(err instanceof ApiError ? err.message : "Failed to load session.");
      });

    return () => {
      active = false;
    };
  }, [
    id,
    initFromSession,
    appendTurn,
    setProgress,
    setSessionStatus,
    setStarting,
    setError,
    navigate,
  ]);

  const pauseMutation = useMutation({
    mutationFn: () => sessionsApi.pause(id!),
    onSuccess: () => {
      setSessionStatus("paused");
      queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Could not pause session.");
    },
  });

  const resumeMutation = useMutation({
    mutationFn: () => sessionsApi.resume(id!),
    onSuccess: async () => {
      setSessionStatus("in_progress");
      queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
      const refreshed = await sessionsApi.get(id!);
      initFromSession(refreshed);
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Could not resume session.");
    },
  });

  const sendTurn = async (actionType: TurnActionType, textOverride?: string) => {
    if (!id || !session || isStreaming || isStarting) return;
    const textValue = (textOverride ?? draft).trim();

    if (actionType === "answer" && !textValue && !(scratchpadShared && scratchpadText.trim())) {
      return;
    }

    setError(null);
    setStreaming(true);
    setConfirmEndEarly(false);

    const sharedSnapshot =
      scratchpadShared && scratchpadText.trim() ? scratchpadText : null;

    if (actionType === "answer") {
      const localIdx = nextLocalTurnIndexRef.current;
      nextLocalTurnIndexRef.current += 1;
      appendTurn({
        id: `local-cand-${localIdx}`,
        turn_index: localIdx,
        phase,
        question_index: currentQuestionIndex,
        speaker: "candidate",
        action_type: "answer",
        transcript: textValue,
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: sharedSnapshot,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: new Date().toISOString(),
      });
      setDraft("");
    }

    const formData = new FormData();
    formData.append("action_type", actionType);
    if (textValue) {
      formData.append("text", textValue);
    }
    if (sharedSnapshot && (actionType === "answer" || actionType === "hint")) {
      formData.append("scratchpad_snapshot", sharedSnapshot);
    }
    formData.append("timed_out", "false");

    let ended = false;
    try {
      await sessionsApi.turnStream(id, formData, {
        onCoachFeedback: (ev) => {
          setCoachFeedback(ev.feedback);
        },
        onInterviewerText: (ev) => {
          appendTurn({
            id: `local-int-${ev.turn_index}`,
            turn_index: ev.turn_index,
            phase: ev.phase,
            question_index: ev.question_index,
            speaker: "interviewer",
            action_type: ev.is_probe ? "probe" : actionType === "hint" ? "hint" : actionType === "rephrase" ? "rephrase" : "question",
            transcript: ev.text,
            word_timestamps: null,
            audio_path: null,
            duration_sec: null,
            scratchpad_snapshot: null,
            timed_out: false,
            clarification_quality: null,
            coach_feedback: null,
            created_at: new Date().toISOString(),
          });
        },
        onSessionEnded: () => {
          ended = true;
          queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
          navigate(`/session/${id}/report`);
        },
        onDone: (ev) => {
          setProgress(ev.current_phase, ev.current_question_index, ev.difficulty_level);
        },
      });

      if (!ended) {
        const refreshed = await sessionsApi.get(id);
        initFromSession(refreshed);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit turn.");
      try {
        const synced = await sessionsApi.get(id);
        initFromSession(synced);
      } catch {
        // Keep current view if sync fetch also fails
      }
    } finally {
      setStreaming(false);
    }
  };

  if (loadingRoom) {
    return (
      <PageShell user={user}>
        <div className="mx-auto max-w-[760px] py-16 text-center text-sm text-[var(--ink-secondary)]">
          Opening interview room...
        </div>
      </PageShell>
    );
  }

  if (!session) {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[600px]">
          <CardContent className="space-y-4 p-6">
            <p className="text-sm text-[var(--signal-red)]">{error ?? "Session not found."}</p>
            <Link to="/">
              <Button variant="outline">Back to Studio Hub</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  const totalCore = session.question_plan?.length ?? 0;
  const phaseLabel =
    phase === "warmup"
      ? "Warm-Up"
      : phase === "closing"
        ? "Closing · Questions for Us?"
        : phase === "finished"
          ? "Completed"
          : `Question ${Math.max(1, currentQuestionIndex + 1)} of ${Math.max(1, totalCore)}`;

  return (
    <PageShell user={user}>
      <div className="space-y-4">
        {/* Room Header Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-5 py-3.5">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-editorial text-2xl text-[var(--ink-primary)]">
                {session.title}
              </h1>
              <Badge variant={session.eval_mode === "coach" ? "accent" : "default"}>
                {session.eval_mode === "coach" ? "Coach Mode" : "Exam Mode"}
              </Badge>
              <Badge>{phaseLabel}</Badge>
            </div>
            <p className="text-xs text-[var(--ink-secondary)]">
              {PERSONA_NAMES[session.persona] ?? session.persona} · Difficulty{" "}
              <span className="font-mono-tabular">{currentDifficultyLevel}/5</span>
              {session.stretch_role_coaching ? " · Stretch Coaching" : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant={scratchpadOpen ? "secondary" : "outline"}
              size="sm"
              onClick={() => setScratchpadOpen(!scratchpadOpen)}
            >
              {scratchpadOpen ? "Hide Scratchpad" : "Scratchpad"}
            </Button>

            {session.status === "in_progress" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={pauseMutation.isPending || isStreaming || isStarting}
                onClick={() => pauseMutation.mutate()}
              >
                {pauseMutation.isPending ? "Pausing..." : "Pause"}
              </Button>
            ) : null}

            {session.status === "in_progress" ? (
              confirmEndEarly ? (
                <div className="flex items-center gap-1.5">
                  <Button
                    type="button"
                    size="sm"
                    disabled={isStreaming || isStarting}
                    onClick={() => void sendTurn("end_early", "")}
                  >
                    Confirm End Early
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmEndEarly(false)}
                  >
                    Cancel
                  </Button>
                </div>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={isStreaming || isStarting}
                  onClick={() => setConfirmEndEarly(true)}
                >
                  End Early
                </Button>
              )
            ) : null}
          </div>
        </div>

        {error ? (
          <div
            role="alert"
            className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-4 py-2.5 text-xs text-[var(--signal-red)]"
          >
            {error}
          </div>
        ) : null}

        {/* Main Workspace: Conversation Sheet + Optional Scratchpad */}
        <div
          className={cn(
            "grid gap-5",
            scratchpadOpen ? "lg:grid-cols-12" : "mx-auto max-w-[760px]",
          )}
        >
          <div className={cn("space-y-4", scratchpadOpen ? "lg:col-span-7" : "")}>
            {session.status === "paused" ? (
              <Card>
                <CardContent className="flex flex-wrap items-center justify-between gap-4 p-5">
                  <div className="space-y-1">
                    <Badge variant="warning">Session Paused</Badge>
                    <p className="text-sm text-[var(--ink-primary)]">
                      Your state is saved cleanly. Resume whenever you are ready.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Link to="/">
                      <Button variant="outline" size="sm">
                        Studio Hub
                      </Button>
                    </Link>
                    <Button
                      size="sm"
                      disabled={resumeMutation.isPending}
                      onClick={() => resumeMutation.mutate()}
                    >
                      {resumeMutation.isPending ? "Resuming..." : "Resume Interview"}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ) : null}

            {/* Editorial Conversation Sheet */}
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
              <div className="max-h-[540px] space-y-5 overflow-y-auto p-6">
                {isStarting && turns.length === 0 ? (
                  <p className="text-sm text-[var(--ink-secondary)]">
                    Preparing your interview plan and opening prompt...
                  </p>
                ) : null}

                {turns.map((turn) => {
                  const isInterviewer = turn.speaker === "interviewer";
                  return (
                    <div
                      key={turn.id}
                      className={cn(
                        "space-y-1.5",
                        isInterviewer
                          ? "border-l-2 border-[var(--accent-primary)] pl-4"
                          : "rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4",
                      )}
                    >
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="font-semibold text-[var(--ink-primary)]">
                          {isInterviewer
                            ? PERSONA_NAMES[session.persona] ?? "Interviewer"
                            : user.display_name}
                        </span>
                        <Badge>
                          {ACTION_BADGE_LABELS[turn.action_type] ?? turn.action_type}
                        </Badge>
                        {turn.scratchpad_snapshot ? (
                          <Badge variant="accent">Scratchpad shared</Badge>
                        ) : null}
                      </div>

                      <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink-primary)]">
                        {turn.transcript}
                      </p>

                      {session.eval_mode === "coach" && turn.coach_feedback ? (
                        <div className="mt-2 rounded border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-3 py-2 text-xs text-[var(--signal-amber)]">
                          <span className="font-semibold">Coach Note: </span>
                          {turn.coach_feedback}
                        </div>
                      ) : null}
                    </div>
                  );
                })}

                {isStreaming ? (
                  <p className="text-xs italic text-[var(--ink-secondary)]">
                    Interviewer is reviewing your response...
                  </p>
                ) : null}
                <div ref={transcriptEndRef} />
              </div>

              {session.eval_mode === "coach" && latestCoachFeedback ? (
                <div className="border-t border-[var(--border-hairline)] bg-[var(--signal-amber-bg)]/60 px-6 py-3 text-xs text-[var(--signal-amber)]">
                  <span className="font-semibold">Latest Coach Feedback: </span>
                  {latestCoachFeedback}
                </div>
              ) : null}

              {/* Composer */}
              {session.status === "in_progress" ? (
                <div className="space-y-3 border-t border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 p-4">
                  <textarea
                    rows={4}
                    value={draft}
                    disabled={isStreaming || isStarting}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void sendTurn("answer");
                      }
                    }}
                    placeholder="Type your response, ask a clarifying question, or toggle Scratchpad to share code/notes..."
                    className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)]/65 focus-visible:outline-none focus-visible:border-[var(--ink-primary)] disabled:opacity-60"
                  />

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={isStreaming || isStarting}
                        onClick={() => void sendTurn("rephrase", "")}
                      >
                        Rephrase
                      </Button>

                      {session.eval_mode === "coach" ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={isStreaming || isStarting}
                          onClick={() => void sendTurn("hint", "")}
                        >
                          Hint / Nudge
                        </Button>
                      ) : null}

                      <span className="text-[11px] text-[var(--ink-secondary)]">
                        Enter to send · Shift+Enter for newline
                      </span>
                    </div>

                    <Button
                      type="button"
                      disabled={
                        isStreaming ||
                        isStarting ||
                        (!draft.trim() && !(scratchpadShared && scratchpadText.trim()))
                      }
                      onClick={() => void sendTurn("answer")}
                    >
                      {isStreaming ? "Sending..." : "Send Answer"}
                    </Button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>

          {scratchpadOpen ? (
            <div className="lg:col-span-5">
              <ShareableScratchpad
                value={scratchpadText}
                onChange={setScratchpadText}
                shared={scratchpadShared}
                onToggleShared={setScratchpadShared}
                onClose={() => setScratchpadOpen(false)}
              />
            </div>
          ) : null}
        </div>
      </div>
    </PageShell>
  );
}
