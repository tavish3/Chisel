import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  type AudioSeekRequest,
  SyncedWaveformPlayer,
} from "../components/audio/SyncedWaveformPlayer";
import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../components/ui/card";
import { cn } from "../components/ui/utils";
import { ApiError, sessionsApi, storiesApi } from "../lib/api";
import { unlockSharedAudioGesture } from "../lib/audio/audioPlayer";
import type {
  AnnotatedSegment,
  EvaluationCompleteEvent,
  EvaluationErrorEvent,
  EvaluationProgressEvent,
  QuestionEvaluation,
  RetakeType,
  SessionTurnItem,
  User,
} from "../lib/types";

interface PageProps {
  user: User;
}

type ReportTab = "overview" | "transcript" | "delivery";

function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || ms < 0) return "";
  const totalSec = Math.floor(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

const ROUND_LABELS: Record<string, string> = {
  behavioral: "Behavioral",
  technical: "Technical",
  case_study: "Case Study",
  hr_culture: "HR & Culture",
};

const PERSONA_LABELS: Record<string, string> = {
  friendly_peer: "Friendly Peer",
  skeptical_hiring_manager: "Skeptical Hiring Manager",
  startup_founder: "Startup Founder",
  bar_raiser: "Bar Raiser",
};

const RED_FLAG_LABELS: Record<string, string> = {
  badmouthing_employer: "Badmouthing Employer",
  no_ownership: "Lack of Ownership",
  dodged_question: "Dodged Question",
  missing_metrics: "Missing Metrics",
  overclaiming: "Overclaiming",
};

const PIPELINE_STEPS: Array<{ key: EvaluationProgressEvent["step"]; label: string }> = [
  { key: "audio_delivery", label: "Preparing Transcript & Pacing" },
  { key: "rubric_grading", label: "Rubric & Evidence Grading" },
  { key: "rewrites", label: "Own-Voice Answer Rewrites" },
  { key: "annotations", label: "Line-by-Line Transcript Annotations" },
  { key: "red_flags", label: "Red Flag Scan" },
  { key: "retake_diff", label: "Comparing Against Parent Session" },
  { key: "synthesizing", label: "Synthesizing Study Checklist" },
];

const RETAKE_LABELS: Record<string, string> = {
  polish: "Polish Retake",
  transfer: "Transfer Retake",
  micro_drill: "Micro-Drill",
};

const SEGMENT_STYLES: Record<AnnotatedSegment["label"], string> = {
  strong: "bg-[var(--signal-green-bg)] text-[var(--signal-green)] border-b border-[var(--signal-green)]",
  vague: "bg-[var(--signal-amber-bg)] text-[var(--signal-amber)] border-b border-[var(--signal-amber)]",
  missed: "bg-[var(--signal-red-bg)] text-[var(--signal-red)] border-b border-[var(--signal-red)]",
  neutral: "bg-[var(--bg-subtle)] text-[var(--ink-primary)] border-b border-[var(--border-hairline)]",
};

interface TextRun {
  text: string;
  segment: AnnotatedSegment | null;
}

function buildAnnotatedRuns(transcript: string, segments: AnnotatedSegment[]): TextRun[] {
  if (!transcript || segments.length === 0) {
    return [{ text: transcript, segment: null }];
  }

  const matched: Array<{ start: number; end: number; segment: AnnotatedSegment }> = [];
  for (const seg of segments) {
    if (!seg.text) continue;
    const idx = transcript.indexOf(seg.text);
    if (idx === -1) continue;
    const start = idx;
    const end = idx + seg.text.length;
    const overlaps = matched.some((m) => start < m.end && end > m.start);
    if (!overlaps) {
      matched.push({ start, end, segment: seg });
    }
  }

  if (matched.length === 0) {
    return [{ text: transcript, segment: null }];
  }

  matched.sort((a, b) => a.start - b.start);
  const runs: TextRun[] = [];
  let cursor = 0;

  for (const item of matched) {
    if (item.start > cursor) {
      runs.push({ text: transcript.slice(cursor, item.start), segment: null });
    }
    runs.push({ text: transcript.slice(item.start, item.end), segment: item.segment });
    cursor = item.end;
  }
  if (cursor < transcript.length) {
    runs.push({ text: transcript.slice(cursor), segment: null });
  }
  return runs;
}

function QuestionCritiqueCard({
  evaluation,
  coreTurns,
}: {
  evaluation: QuestionEvaluation;
  coreTurns: SessionTurnItem[];
}) {
  const [showRewrite, setShowRewrite] = useState(false);

  const smartClarifications = coreTurns.filter(
    (t) =>
      t.speaker === "candidate" &&
      t.action_type === "clarify" &&
      t.clarification_quality === "smart",
  ).length;
  const probeCount = coreTurns.filter(
    (t) => t.speaker === "interviewer" && t.action_type === "probe",
  ).length;

  const confidenceVariant =
    evaluation.confidence === "high"
      ? "success"
      : evaluation.confidence === "medium"
        ? "warning"
        : "danger";

  return (
    <Card data-testid={`question-critique-${evaluation.question_index}`}>
      <CardHeader className="border-b border-[var(--border-hairline)] pb-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono-tabular text-xs font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                Question {evaluation.question_index + 1}
              </span>
              <Badge variant={confidenceVariant}>
                {evaluation.confidence.toUpperCase()} Confidence
              </Badge>
              {evaluation.timed_out ? <Badge variant="warning">Timed Out</Badge> : null}
              {smartClarifications > 0 ? (
                <Badge variant="success">
                  {smartClarifications} Smart Clarification{smartClarifications > 1 ? "s" : ""}
                </Badge>
              ) : null}
              {probeCount > 0 ? (
                <Badge>
                  {probeCount} Probe{probeCount > 1 ? "s" : ""}
                </Badge>
              ) : null}
            </div>
            <h3 className="font-editorial text-2xl leading-snug text-[var(--ink-primary)]">
              {evaluation.question_text}
            </h3>
            <p className="text-xs text-[var(--ink-secondary)]">{evaluation.confidence_reason}</p>
          </div>
          <div className="shrink-0 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3.5 py-2 text-right">
            <div className="text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
              Score
            </div>
            <div className="font-mono-tabular text-xl font-semibold text-[var(--ink-primary)]">
              {evaluation.score.toFixed(1)}
              <span className="text-xs font-normal text-[var(--ink-secondary)]">/10</span>
            </div>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-5">
        {evaluation.timed_out && evaluation.timeout_diagnosis ? (
          <div className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-4 py-3 text-xs text-[var(--signal-amber)]">
            <span className="font-semibold">Timeout Diagnosis: </span>
            {evaluation.timeout_diagnosis}
          </div>
        ) : null}

        <div className="rounded-md border-l-2 border-[var(--accent-primary)] bg-[var(--bg-canvas)] px-4 py-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
            Evidence Quote
          </div>
          <blockquote className="mt-1 text-sm italic leading-relaxed text-[var(--ink-primary)]">
            &ldquo;{evaluation.evidence_quote || "No candidate response quote recorded."}&rdquo;
          </blockquote>
        </div>

        <div className="grid gap-3 md:grid-cols-3">
          <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5">
            <div className="text-xs font-semibold text-[var(--signal-green)]">What&apos;s Good</div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-primary)]">
              {evaluation.whats_good}
            </p>
          </div>
          <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5">
            <div className="text-xs font-semibold text-[var(--signal-amber)]">
              What&apos;s Missing
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-primary)]">
              {evaluation.whats_missing}
            </p>
          </div>
          <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5">
            <div className="text-xs font-semibold text-[var(--accent-primary)]">
              How to Improve
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-primary)]">
              {evaluation.how_to_improve}
            </p>
          </div>
        </div>

        <div className="border-t border-[var(--border-hairline)] pt-3">
          <Button
            type="button"
            variant={showRewrite ? "secondary" : "outline"}
            size="sm"
            onClick={() => setShowRewrite((prev) => !prev)}
          >
            {showRewrite ? "Hide Rewrite in Your Voice" : "Rewrite in Your Voice"}
          </Button>

          {showRewrite ? (
            <div className="mt-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/50 p-4">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                Your Experience, Tightened
              </div>
              <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink-primary)]">
                {evaluation.own_voice_rewrite}
              </p>
            </div>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

export function ReportPage({ user }: PageProps) {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<ReportTab>("overview");
  const [liveProgress, setLiveProgress] = useState<EvaluationProgressEvent | null>(null);
  const [completedSteps, setCompletedSteps] = useState<string[]>([]);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [activeSegmentNote, setActiveSegmentNote] = useState<AnnotatedSegment | null>(null);
  const [seekRequest, setSeekRequest] = useState<AudioSeekRequest | null>(null);
  const [selectedDrillIndices, setSelectedDrillIndices] = useState<number[]>([]);
  const [retakeError, setRetakeError] = useState<string | null>(null);
  const [savingTurnId, setSavingTurnId] = useState<string | null>(null);
  const [savedStoryTurnIds, setSavedStoryTurnIds] = useState<Record<string, string>>({});
  const [storySaveError, setStorySaveError] = useState<string | null>(null);
  const seekNonceRef = useRef(0);

  const requestAudioSeek = useCallback((turnIndex: number, startMs: number) => {
    seekNonceRef.current += 1;
    setSeekRequest({
      turnIndex,
      startMs,
      nonce: seekNonceRef.current,
    });
  }, []);

  const handleSeekHandled = useCallback((nonce: number) => {
    setSeekRequest((prev) => (prev?.nonce === nonce ? null : prev));
  }, []);

  const handleTabChange = useCallback((nextTab: ReportTab) => {
    if (nextTab !== "transcript") {
      setSeekRequest(null);
    }
    setActiveTab(nextTab);
  }, []);

  useEffect(() => {
    setActiveTab("overview");
    setLiveProgress(null);
    setCompletedSteps([]);
    setStreamError(null);
    setActiveSegmentNote(null);
    setSeekRequest(null);
    setRetakeError(null);
    setSavingTurnId(null);
    setStorySaveError(null);
  }, [id]);

  const {
    data: session,
    isLoading,
    error: fetchError,
  } = useQuery({
    queryKey: ["session", id],
    queryFn: () => sessionsApi.get(id!),
    enabled: Boolean(id),
  });

  useEffect(() => {
    if (!id || !session || session.status !== "evaluating") {
      return;
    }

    setStreamError(null);
    const es = new EventSource(`/api/sessions/${id}/evaluation-stream`);

    const onProgress = (evt: Event) => {
      const msgEvt = evt as MessageEvent<string>;
      try {
        const parsed = JSON.parse(msgEvt.data) as EvaluationProgressEvent;
        setLiveProgress(parsed);
        setCompletedSteps((prev) =>
          prev.includes(parsed.step) ? prev : [...prev, parsed.step],
        );
      } catch {
        // Ignore malformed frame
      }
    };

    const onComplete = (evt: Event) => {
      const msgEvt = evt as MessageEvent<string>;
      try {
        JSON.parse(msgEvt.data) as EvaluationCompleteEvent;
      } catch {
        // Proceed to refresh regardless
      }
      es.close();
      void queryClient.invalidateQueries({ queryKey: ["session", id] });
    };

    const onError = (evt: Event) => {
      if (evt instanceof MessageEvent && evt.data) {
        try {
          const parsed = JSON.parse(evt.data) as EvaluationErrorEvent;
          setStreamError(parsed.message);
        } catch {
          setStreamError("Evaluation failed.");
        }
        es.close();
        void queryClient.invalidateQueries({ queryKey: ["session", id] });
        return;
      }
      if (es.readyState === EventSource.CLOSED) {
        void queryClient.invalidateQueries({ queryKey: ["session", id] });
      }
    };

    es.addEventListener("progress", onProgress);
    es.addEventListener("complete", onComplete);
    es.addEventListener("error", onError);

    return () => {
      es.removeEventListener("progress", onProgress);
      es.removeEventListener("complete", onComplete);
      es.removeEventListener("error", onError);
      es.close();
    };
  }, [id, session?.status, queryClient]);

  const retryMutation = useMutation({
    mutationFn: () => sessionsApi.retryEvaluation(id!),
    onSuccess: () => {
      setLiveProgress(null);
      setCompletedSteps([]);
      setStreamError(null);
      void queryClient.invalidateQueries({ queryKey: ["session", id] });
    },
    onError: (err) => {
      setStreamError(err instanceof ApiError ? err.message : "Failed to retry evaluation.");
    },
  });

  const retakeMutation = useMutation({
    mutationFn: ({
      retakeType,
      questionIndices,
    }: {
      retakeType: RetakeType;
      questionIndices?: number[];
    }) => {
      if (session?.modality === "voice") {
        unlockSharedAudioGesture();
      }
      return sessionsApi.retake(id!, {
        retake_type: retakeType,
        question_indices: questionIndices,
      });
    },
    onSuccess: (created) => {
      setRetakeError(null);
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/session/${created.session_id}`);
    },
    onError: (err) => {
      setRetakeError(err instanceof ApiError ? err.message : "Could not create retake session.");
    },
  });

  const saveStoryMutation = useMutation({
    mutationFn: (turnId: string) => {
      setSavingTurnId(turnId);
      setStorySaveError(null);
      return storiesApi.create({ source_turn_id: turnId });
    },
    onSuccess: (created, turnId) => {
      setSavingTurnId(null);
      setSavedStoryTurnIds((prev) => ({ ...prev, [turnId]: created.id }));
      void queryClient.invalidateQueries({ queryKey: ["stories"] });
    },
    onError: (err) => {
      setSavingTurnId(null);
      if (err instanceof ApiError && err.status === 409) {
        void queryClient.invalidateQueries({ queryKey: ["stories"] });
        return;
      }
      setStorySaveError(err instanceof ApiError ? err.message : "Failed to save story.");
    },
  });

  const { data: savedStories = [] } = useQuery({
    queryKey: ["stories", "all"],
    queryFn: () => storiesApi.list(),
    enabled: Boolean(session?.report),
  });

  const persistedSavedTurnIds = useMemo(() => {
    const merged: Record<string, string> = { ...savedStoryTurnIds };
    for (const entry of savedStories) {
      if (entry.source_turn_id) {
        merged[entry.source_turn_id] = entry.id;
      }
    }
    return merged;
  }, [savedStories, savedStoryTurnIds]);

  useEffect(() => {
    const evals = session?.report?.question_evaluations ?? [];
    if (evals.length === 0) {
      setSelectedDrillIndices([]);
      return;
    }
    const candidates =
      session?.retake_type === "micro_drill"
        ? evals.filter((q) => q.score < 8.0)
        : evals;
    const sorted = [...candidates].sort((a, b) => a.score - b.score);
    const defaultPick = sorted.slice(0, Math.min(2, sorted.length)).map((q) => q.question_index);
    setSelectedDrillIndices(defaultPick);
  }, [session?.id, session?.retake_type, session?.report?.question_evaluations]);

  const segmentsByTurn = useMemo(() => {
    const map = new Map<number, AnnotatedSegment[]>();
    for (const seg of session?.report?.annotated_transcript ?? []) {
      const list = map.get(seg.turn_index) ?? [];
      list.push(seg);
      map.set(seg.turn_index, list);
    }
    return map;
  }, [session?.report?.annotated_transcript]);

  // Group strictly on phase === "core" so warmup (-1) and closing (-1) never merge into Q1
  const coreTurnsByQuestion = useMemo(() => {
    const map = new Map<number, SessionTurnItem[]>();
    for (const turn of session?.turns ?? []) {
      if (turn.phase !== "core") continue;
      const list = map.get(turn.question_index) ?? [];
      list.push(turn);
      map.set(turn.question_index, list);
    }
    return map;
  }, [session?.turns]);

  const audioTurns = useMemo(
    () =>
      (session?.turns ?? []).filter(
        (turn) => turn.speaker === "candidate" && Boolean(turn.audio_path),
      ),
    [session?.turns],
  );

  const audioTurnIndexSet = useMemo(
    () => new Set(audioTurns.map((t) => t.turn_index)),
    [audioTurns],
  );

  if (isLoading) {
    return (
      <PageShell user={user}>
        <div className="mx-auto max-w-[960px] py-16 text-center text-sm text-[var(--ink-secondary)]">
          Loading diagnostic report...
        </div>
      </PageShell>
    );
  }

  if (fetchError || !session) {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[640px]">
          <CardContent className="space-y-4 p-6">
            <p className="text-sm text-[var(--signal-red)]">
              {fetchError instanceof ApiError ? fetchError.message : "Could not load session report."}
            </p>
            <Link to="/">
              <Button variant="outline">Back to Studio Hub</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  if (
    session.status === "setup" ||
    session.status === "in_progress" ||
    session.status === "paused"
  ) {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[640px]">
          <CardHeader>
            <Badge>{session.status}</Badge>
            <CardTitle className="mt-2">{session.title}</CardTitle>
            <CardDescription>
              This interview has not finished yet. Return to the interview room to continue.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Link to={`/session/${session.id}`}>
              <Button>Return to Interview Room</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  if (session.status === "partial" && !session.report) {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[680px]">
          <CardHeader>
            <Badge variant="warning">Partial · 0 Core Questions Attempted</Badge>
            <CardTitle className="mt-2">{session.title}</CardTitle>
            <CardDescription>
              You ended this interview before answering any core questions, so no diagnostic report
              or score was generated.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-3">
            <Link to="/setup">
              <Button>Configure New Interview</Button>
            </Link>
            <Link to="/">
              <Button variant="outline">Back to Studio Hub</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  if (session.status === "failed") {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[680px] border-[#F0C6C5]">
          <CardHeader>
            <Badge variant="danger">Evaluation Failed</Badge>
            <CardTitle className="mt-2">{session.title}</CardTitle>
            <CardDescription>
              {streamError ??
                "Post-interview grading did not complete cleanly. Your transcript is preserved safely."}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-3">
            <Button
              disabled={retryMutation.isPending}
              onClick={() => retryMutation.mutate()}
            >
              {retryMutation.isPending ? "Retrying Evaluation..." : "Retry Evaluation"}
            </Button>
            <Link to="/">
              <Button variant="outline">Back to Studio Hub</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  if (session.status === "evaluating" || !session.report) {
    const pct = liveProgress?.percent ?? 8;
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[680px]" data-testid="evaluation-progress-card">
          <CardHeader>
            <div className="flex items-center justify-between gap-3">
              <Badge variant="accent">Evaluating Session</Badge>
              <span className="font-mono-tabular text-xs font-semibold text-[var(--ink-primary)]">
                {pct}%
              </span>
            </div>
            <CardTitle className="mt-2">{session.title}</CardTitle>
            <CardDescription>
              {liveProgress?.message ?? "Running parallel diagnostic rubric, rewrite, and annotation pipeline..."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="h-2 w-full overflow-hidden rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)]">
              <div
                className="h-full bg-[var(--accent-primary)] transition-all duration-300"
                style={{ width: `${pct}%` }}
              />
            </div>

            <div className="space-y-2">
              {PIPELINE_STEPS.filter(
                (step) => step.key !== "retake_diff" || Boolean(session.parent_session_id),
              ).map((step) => {
                const isDone = completedSteps.includes(step.key);
                const isCurrent = liveProgress?.step === step.key;
                return (
                  <div
                    key={step.key}
                    className={cn(
                      "flex items-center justify-between rounded-md border px-3.5 py-2 text-xs",
                      isDone
                        ? "border-[#C3E3D1] bg-[var(--signal-green-bg)]/60 text-[var(--signal-green)]"
                        : isCurrent
                          ? "border-[var(--ink-primary)] bg-[var(--bg-subtle)] text-[var(--ink-primary)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)]",
                    )}
                  >
                    <span className="font-medium">{step.label}</span>
                    <span className="font-mono-tabular">
                      {isDone ? "Done" : isCurrent ? "Active" : "Pending"}
                    </span>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  const report = session.report;
  const isMicroDrill = session.retake_type === "micro_drill";
  const drillAgainIndices = report.question_evaluations
    .filter((q) => q.score < 8.0)
    .sort((a, b) => a.score - b.score)
    .slice(0, 2)
    .map((q) => q.question_index);
  const canDrillAgain = isMicroDrill && drillAgainIndices.length > 0;
  const canCreateRetake =
    session.attempted_core_questions >= 1 && report.question_evaluations.length > 0;

  const toggleDrillIndex = (qIdx: number) => {
    setSelectedDrillIndices((prev) => {
      if (prev.includes(qIdx)) {
        return prev.filter((item) => item !== qIdx);
      }
      if (prev.length >= 2) {
        return [prev[1], qIdx];
      }
      return [...prev, qIdx];
    });
  };

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[980px] space-y-6">
        {/* Editorial Report Header */}
        <div className="flex flex-wrap items-end justify-between gap-6 border-b border-[var(--border-hairline)] pb-6 md:flex-nowrap">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={session.eval_mode === "coach" ? "accent" : "default"}>
                {session.eval_mode === "coach" ? "Coach Mode" : "Exam Mode"}
              </Badge>
              <Badge>{ROUND_LABELS[session.round_type] ?? session.round_type}</Badge>
              {session.retake_type ? (
                <Badge variant="accent">
                  {RETAKE_LABELS[session.retake_type] ?? session.retake_type}
                </Badge>
              ) : null}
              {report.retake_comparison ? (
                <Badge
                  data-testid="retake-delta-pill"
                  variant={
                    report.retake_comparison.score_delta > 0
                      ? "success"
                      : report.retake_comparison.score_delta < 0
                        ? "danger"
                        : "default"
                  }
                >
                  {report.retake_comparison.score_delta >= 0 ? "+" : ""}
                  {report.retake_comparison.score_delta} pts vs Parent
                </Badge>
              ) : null}
              {session.status === "partial" ? (
                <Badge variant="warning">Partial · Ended Early</Badge>
              ) : null}
              {session.stretch_role_coaching ? (
                <Badge variant="accent">Stretch Coaching</Badge>
              ) : null}
            </div>
            <h1 className="font-editorial text-4xl leading-tight text-[var(--ink-primary)]">
              {session.title}
            </h1>
            <p className="text-xs text-[var(--ink-secondary)]">
              {session.target_role} · {PERSONA_LABELS[session.persona] ?? session.persona} ·{" "}
              {session.attempted_core_questions} core question
              {session.attempted_core_questions === 1 ? "" : "s"} evaluated
            </p>
          </div>

          <div className="ml-auto flex shrink-0 flex-wrap items-center justify-end gap-5">
            <div
              data-testid="report-grade-header"
              className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-4 text-right"
            >
              <div className="text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
                Overall Diagnostic
              </div>
              <div className="mt-1 font-editorial text-5xl leading-none text-[var(--ink-primary)]">
                {session.letter_grade ?? "—"}
                <span className="mx-2 text-[var(--ink-secondary)]">·</span>
                <span className="font-mono-tabular text-4xl">
                  {session.overall_score ?? 0}/100
                </span>
              </div>
            </div>
            {canDrillAgain ? (
              <Button
                data-testid="drill-again-button"
                disabled={retakeMutation.isPending}
                onClick={() =>
                  retakeMutation.mutate({
                    retakeType: "micro_drill",
                    questionIndices: drillAgainIndices,
                  })
                }
              >
                {retakeMutation.isPending ? "Launching Drill..." : "Drill Again"}
              </Button>
            ) : null}
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div
            role="tablist"
            aria-label="Diagnostic report sections"
            className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "overview"}
              onClick={() => handleTabChange("overview")}
              className={cn(
                "rounded px-4 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                activeTab === "overview"
                  ? "border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
              )}
            >
              Overview
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "transcript"}
              onClick={() => handleTabChange("transcript")}
              className={cn(
                "rounded px-4 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                activeTab === "transcript"
                  ? "border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
              )}
            >
              Transcript &amp; Critique
            </button>
            {session.modality === "voice" ? (
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "delivery"}
                onClick={() => handleTabChange("delivery")}
                className={cn(
                  "rounded px-4 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                  activeTab === "delivery"
                    ? "border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                    : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                )}
              >
                Voice Delivery
              </button>
            ) : null}
          </div>

          <Link to="/setup">
            <Button variant="outline" size="sm">
              New Practice Session
            </Button>
          </Link>
        </div>

        {activeTab === "overview" ? (
          <div className="space-y-6">
            {/* 5 Rubric Pillars */}
            <Card>
              <CardHeader>
                <CardTitle>Rubric Breakdown</CardTitle>
                <CardDescription>
                  Five round-specific pillars scored 0.0 to 10.0 against{" "}
                  {session.target_level.toUpperCase()} expectations.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {report.rubric_scores.map((pillar) => {
                  const pct = Math.max(0, Math.min(100, pillar.score * 10));
                  return (
                    <div
                      key={pillar.pillar}
                      className="space-y-1.5 border-b border-[var(--border-hairline)] pb-4 last:border-b-0 last:pb-0"
                    >
                      <div className="flex items-center justify-between gap-2 text-sm">
                        <span className="font-semibold text-[var(--ink-primary)]">
                          {pillar.pillar}
                        </span>
                        <span className="font-mono-tabular font-semibold text-[var(--ink-primary)]">
                          {pillar.score.toFixed(1)}/10
                        </span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)]">
                        <div
                          className="h-full bg-[var(--accent-primary)]"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <p className="text-xs leading-relaxed text-[var(--ink-secondary)]">
                        {pillar.rationale}
                      </p>
                    </div>
                  );
                })}
              </CardContent>
            </Card>

            <div className="grid gap-6 lg:grid-cols-12">
              {/* Areas of Improvement */}
              <Card className="lg:col-span-7">
                <CardHeader>
                  <CardTitle>Areas of Improvement</CardTitle>
                  <CardDescription>
                    Highest-leverage adjustments synthesized into your study checklist.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {report.areas_of_improvement.length === 0 ? (
                    <p className="text-xs text-[var(--ink-secondary)]">
                      No priority improvement areas returned.
                    </p>
                  ) : (
                    report.areas_of_improvement.map((item, idx) => (
                      <div
                        key={`${item.area}-${idx}`}
                        className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-semibold text-[var(--ink-primary)]">
                            {item.area}
                          </span>
                          <Badge
                            variant={
                              item.priority === "high"
                                ? "danger"
                                : item.priority === "medium"
                                  ? "warning"
                                  : "default"
                            }
                          >
                            {item.priority} priority
                          </Badge>
                        </div>
                        <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                          {item.actionable_tip}
                        </p>
                      </div>
                    ))
                  )}
                </CardContent>
              </Card>

              {/* Red Flags + Closing Questions Grade */}
              <div className="space-y-6 lg:col-span-5">
                <Card>
                  <CardHeader>
                    <CardTitle>Red Flag Scan</CardTitle>
                    <CardDescription>
                      Signals that could raise concern in a real hiring debrief.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    {report.red_flags.length === 0 ? (
                      <div className="rounded-md border border-[#C3E3D1] bg-[var(--signal-green-bg)] px-3.5 py-3 text-xs text-[var(--signal-green)]">
                        No red flags detected across your responses.
                      </div>
                    ) : (
                      report.red_flags.map((rf, idx) => (
                        <div
                          key={`${rf.category}-${idx}`}
                          className={cn(
                            "rounded-md border p-3.5 text-xs",
                            rf.severity === "critical"
                              ? "border-[#F0C6C5] bg-[var(--signal-red-bg)]"
                              : "border-[#EED9B3] bg-[var(--signal-amber-bg)]",
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[var(--ink-primary)]">
                              {RED_FLAG_LABELS[rf.category] ?? rf.category}
                            </span>
                            <Badge variant={rf.severity === "critical" ? "danger" : "warning"}>
                              {rf.severity}
                            </Badge>
                          </div>
                          {rf.evidence_quote ? (
                            <p className="mt-1.5 italic text-[var(--ink-primary)]">
                              &ldquo;{rf.evidence_quote}&rdquo;
                            </p>
                          ) : null}
                          <p className="mt-1 text-[var(--ink-secondary)]">{rf.explanation}</p>
                        </div>
                      ))
                    )}
                  </CardContent>
                </Card>

                {report.closing_questions_grade ? (
                  <Card>
                    <CardHeader>
                      <div className="flex items-center justify-between gap-2">
                        <CardTitle>Closing Questions</CardTitle>
                        <span className="font-mono-tabular text-lg font-semibold text-[var(--ink-primary)]">
                          {report.closing_questions_grade.score.toFixed(1)}/10
                        </span>
                      </div>
                      <CardDescription>
                        Quality of your &ldquo;Questions for Us?&rdquo; engagement.
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <p className="text-xs leading-relaxed text-[var(--ink-primary)]">
                        {report.closing_questions_grade.feedback}
                      </p>
                    </CardContent>
                  </Card>
                ) : null}
              </div>
            </div>

            {/* Retake Comparison Diff (when parent session exists) */}
            {report.retake_comparison ? (
              <Card data-testid="retake-comparison-card">
                <CardHeader className="border-b border-[var(--border-hairline)] pb-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <CardTitle>Retake Comparison</CardTitle>
                      <CardDescription>
                        Comparative evaluation against your parent session.
                      </CardDescription>
                    </div>
                    <Link
                      to={`/session/${report.retake_comparison.parent_session_id}/report`}
                      className="text-xs font-medium text-[var(--accent-primary)] hover:underline"
                    >
                      View Parent Report →
                    </Link>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4 pt-5">
                  <p className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-4 py-3 text-sm leading-relaxed text-[var(--ink-primary)]">
                    {report.retake_comparison.verdict}
                  </p>

                  {Object.keys(report.retake_comparison.pillar_deltas).length > 0 ? (
                    <div className="flex flex-wrap gap-2">
                      {Object.entries(report.retake_comparison.pillar_deltas).map(
                        ([pillar, delta]) => (
                          <div
                            key={pillar}
                            className="flex items-center gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs"
                          >
                            <span className="text-[var(--ink-secondary)]">{pillar}</span>
                            <span
                              className={cn(
                                "font-mono-tabular font-semibold",
                                delta > 0
                                  ? "text-[var(--signal-green)]"
                                  : delta < 0
                                    ? "text-[var(--signal-red)]"
                                    : "text-[var(--ink-primary)]",
                              )}
                            >
                              {delta >= 0 ? `+${delta.toFixed(1)}` : delta.toFixed(1)}
                            </span>
                          </div>
                        ),
                      )}
                    </div>
                  ) : null}

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="rounded-md border border-[#C3E3D1] bg-[var(--signal-green-bg)]/50 p-4">
                      <div className="text-xs font-semibold text-[var(--signal-green)]">
                        Improvements Verified
                      </div>
                      <ul className="mt-2 space-y-1.5 text-xs text-[var(--ink-primary)]">
                        {report.retake_comparison.improvements_verified.map((item, idx) => (
                          <li key={idx}>• {item}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)]/50 p-4">
                      <div className="text-xs font-semibold text-[var(--signal-amber)]">
                        Remaining Gaps
                      </div>
                      <ul className="mt-2 space-y-1.5 text-xs text-[var(--ink-primary)]">
                        {report.retake_comparison.remaining_gaps.map((item, idx) => (
                          <li key={idx}>• {item}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                </CardContent>
              </Card>
            ) : null}

            {/* 1-Click Retake & Micro-Drill Actions */}
            {canCreateRetake ? (
              isMicroDrill && !canDrillAgain ? (
                <Card data-testid="micro-drill-cleared-card">
                  <CardContent className="flex flex-wrap items-center justify-between gap-4 p-6">
                    <div className="space-y-1">
                      <div className="text-sm font-semibold text-[var(--signal-green)]">
                        Micro-Drill Target Cleared (≥ 8.0/10)
                      </div>
                      <p className="text-xs text-[var(--ink-secondary)]">
                        Every drilled question scored 8.0 or higher—no further re-drill needed.
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Link to="/history">
                        <Button variant="outline" size="sm">
                          Back to Archive
                        </Button>
                      </Link>
                      <Link to="/setup">
                        <Button size="sm">New Practice Session</Button>
                      </Link>
                    </div>
                  </CardContent>
                </Card>
              ) : (
                <Card data-testid="retake-actions-card">
                  <CardHeader>
                    <CardTitle>Retake &amp; Targeted Drills</CardTitle>
                    <CardDescription>
                      {isMicroDrill
                        ? "A drilled question scored under 8.0. Re-drill to lock in a stronger answer."
                        : "Polish the exact same questions, transfer skills to fresh prompts, or drill 1–2 weak questions."}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    {retakeError ? (
                      <div className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-3.5 py-2.5 text-xs text-[var(--signal-red)]">
                        {retakeError}
                      </div>
                    ) : null}

                    {!isMicroDrill ? (
                      <div className="flex flex-wrap gap-3">
                        <Button
                          disabled={retakeMutation.isPending}
                          onClick={() => retakeMutation.mutate({ retakeType: "polish" })}
                        >
                          Polish This Round
                        </Button>
                        <Button
                          variant="outline"
                          disabled={retakeMutation.isPending}
                          onClick={() => retakeMutation.mutate({ retakeType: "transfer" })}
                        >
                          Transfer Mode (Fresh Questions)
                        </Button>
                      </div>
                    ) : null}

                    <div className="space-y-2.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="text-xs font-semibold text-[var(--ink-primary)]">
                            {isMicroDrill
                              ? "Questions Under 8.0 (Select 1–2 Questions)"
                              : "Single-Question Micro-Drill (Select 1–2 Questions)"}
                          </div>
                          <p className="text-[11px] text-[var(--ink-secondary)]">
                            Seeds your drill with prior gap notes. Excluded from Exam Readiness &amp;
                            Trends.
                          </p>
                        </div>
                        <Button
                          variant={isMicroDrill ? "primary" : "secondary"}
                          size="sm"
                          disabled={retakeMutation.isPending || selectedDrillIndices.length === 0}
                          onClick={() =>
                            retakeMutation.mutate({
                              retakeType: "micro_drill",
                              questionIndices: selectedDrillIndices,
                            })
                          }
                        >
                          {isMicroDrill ? "Drill Again" : "Start Micro-Drill"}
                        </Button>
                      </div>

                      <div className="space-y-1.5">
                        {(isMicroDrill
                          ? report.question_evaluations.filter((q) => q.score < 8.0)
                          : report.question_evaluations
                        ).map((q) => {
                          const checked = selectedDrillIndices.includes(q.question_index);
                          return (
                            <label
                              key={q.question_index}
                              className="flex cursor-pointer items-center justify-between gap-3 rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
                            >
                              <span className="flex items-center gap-2.5">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => toggleDrillIndex(q.question_index)}
                                  className="h-4 w-4 accent-[var(--accent-primary)] cursor-pointer"
                                />
                                <span className="font-mono-tabular font-semibold text-[var(--ink-secondary)]">
                                  Q{q.question_index + 1}
                                </span>
                                <span className="text-[var(--ink-primary)]">{q.question_text}</span>
                              </span>
                              <span className="shrink-0 font-mono-tabular font-semibold text-[var(--ink-primary)]">
                                {q.score.toFixed(1)}/10
                              </span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  </CardContent>
                </Card>
              )
            ) : null}
          </div>
        ) : activeTab === "transcript" ? (
          <div className="space-y-6">
            {session.modality === "voice" && audioTurns.length > 0 ? (
              <div className="sticky top-20 z-20">
                <SyncedWaveformPlayer
                  sessionId={session.id}
                  audioTurns={audioTurns}
                  seekRequest={seekRequest}
                  onSeekHandled={handleSeekHandled}
                />
              </div>
            ) : null}

            {/* Annotated Transcript */}
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <CardTitle>Annotated Transcript</CardTitle>
                    <CardDescription>
                      Hover or click any highlighted span to read line-level diagnostic notes.
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <span className="rounded px-2 py-0.5 bg-[var(--signal-green-bg)] text-[var(--signal-green)] font-medium">
                      Strong
                    </span>
                    <span className="rounded px-2 py-0.5 bg-[var(--signal-amber-bg)] text-[var(--signal-amber)] font-medium">
                      Vague
                    </span>
                    <span className="rounded px-2 py-0.5 bg-[var(--signal-red-bg)] text-[var(--signal-red)] font-medium">
                      Missed
                    </span>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                {storySaveError ? (
                  <div className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-4 py-2.5 text-xs text-[var(--signal-red)]">
                    {storySaveError}
                  </div>
                ) : null}
                {activeSegmentNote?.tooltip_note ? (
                  <div className="flex items-start justify-between gap-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-4 py-3 text-xs">
                    <div>
                      <span className="font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                        Annotation Note ({activeSegmentNote.label}):{" "}
                      </span>
                      <span className="text-[var(--ink-primary)]">
                        {activeSegmentNote.tooltip_note}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveSegmentNote(null)}
                      className="text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] cursor-pointer"
                    >
                      Dismiss
                    </button>
                  </div>
                ) : null}

                <div className="space-y-4">
                  {session.turns.map((turn) => {
                    const isInterviewer = turn.speaker === "interviewer";
                    const segs = isInterviewer ? [] : segmentsByTurn.get(turn.turn_index) ?? [];
                    const runs = buildAnnotatedRuns(turn.transcript, segs);
                    const phaseBadge =
                      turn.phase === "warmup"
                        ? "Warm-Up"
                        : turn.phase === "closing"
                          ? "Closing"
                          : `Core Q${turn.question_index + 1}`;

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
                              ? PERSONA_LABELS[session.persona] ?? "Interviewer"
                              : user.display_name}
                          </span>
                          <Badge>{phaseBadge}</Badge>
                          <Badge>{turn.action_type}</Badge>
                          {turn.timed_out ? <Badge variant="warning">Timed Out</Badge> : null}
                          {turn.clarification_quality === "smart" ? (
                            <Badge variant="success">Smart Clarification</Badge>
                          ) : null}
                          {!isInterviewer && audioTurnIndexSet.has(turn.turn_index) ? (
                            <button
                              type="button"
                              onClick={() => requestAudioSeek(turn.turn_index, 0)}
                              className="font-mono-tabular text-[11px] font-medium text-[var(--accent-primary)] hover:underline cursor-pointer"
                            >
                              Play Turn Audio
                            </button>
                          ) : null}
                          {!isInterviewer && turn.transcript.trim().length > 0 ? (
                            persistedSavedTurnIds[turn.id] ? (
                              <Link
                                to="/stories"
                                className="ml-auto text-[11px] font-medium text-[var(--signal-green)] hover:underline"
                              >
                                Saved to Story Bank →
                              </Link>
                            ) : (
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                disabled={savingTurnId === turn.id}
                                onClick={() => saveStoryMutation.mutate(turn.id)}
                                className="ml-auto h-7 px-2.5 text-[11px]"
                              >
                                {savingTurnId === turn.id ? "Saving Story..." : "Save to Story Bank"}
                              </Button>
                            )
                          ) : null}
                        </div>

                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink-primary)]">
                          {runs.map((run, idx) =>
                            run.segment ? (
                              <button
                                key={`${turn.turn_index}-${idx}`}
                                type="button"
                                title={run.segment.tooltip_note ?? run.segment.label}
                                onClick={() => {
                                  setActiveSegmentNote(run.segment);
                                  if (
                                    run.segment?.start_ms !== null &&
                                    run.segment?.start_ms !== undefined &&
                                    audioTurnIndexSet.has(turn.turn_index)
                                  ) {
                                    requestAudioSeek(turn.turn_index, run.segment.start_ms);
                                  }
                                }}
                                className={cn(
                                  "rounded-sm px-0.5 text-left transition-opacity hover:opacity-85 cursor-pointer",
                                  SEGMENT_STYLES[run.segment.label],
                                )}
                              >
                                {run.text}
                                {run.segment.start_ms !== null &&
                                run.segment.start_ms !== undefined &&
                                audioTurnIndexSet.has(turn.turn_index) ? (
                                  <span className="ml-1 font-mono-tabular text-[10px] opacity-75">
                                    [{formatMs(run.segment.start_ms)}]
                                  </span>
                                ) : null}
                              </button>
                            ) : (
                              <span key={`${turn.turn_index}-${idx}`}>{run.text}</span>
                            ),
                          )}
                        </p>

                        {turn.scratchpad_snapshot ? (
                          <pre className="mt-2 overflow-x-auto rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3 font-mono-tabular text-xs text-[var(--ink-primary)]">
                            {turn.scratchpad_snapshot}
                          </pre>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              </CardContent>
            </Card>

            {/* Per-Question 4-Part Evidence Critique Cards */}
            <div className="space-y-4">
              <h2 className="font-editorial text-3xl text-[var(--ink-primary)]">
                Per-Question Evidence Critique
              </h2>
              {report.question_evaluations.map((qEval) => (
                <QuestionCritiqueCard
                  key={qEval.question_index}
                  evaluation={qEval}
                  coreTurns={coreTurnsByQuestion.get(qEval.question_index) ?? []}
                />
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-6" data-testid="voice-delivery-tab">
            {report.voice_delivery_metrics ? (
              <>
                <Card>
                  <CardHeader>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <CardTitle>Voice Delivery &amp; Pacing</CardTitle>
                        <CardDescription>
                          Deterministic Pass 2 verbatim word-timestamp metrics across core responses.
                        </CardDescription>
                      </div>
                      <Badge
                        variant={
                          report.voice_delivery_metrics.pace_assessment === "optimal"
                            ? "success"
                            : "warning"
                        }
                      >
                        {report.voice_delivery_metrics.pace_assessment.toUpperCase()} PACE
                      </Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-5">
                    <div className="grid gap-4 sm:grid-cols-4">
                      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                        <div className="text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
                          Average Pace
                        </div>
                        <div className="mt-1 font-mono-tabular text-2xl font-semibold text-[var(--ink-primary)]">
                          {report.voice_delivery_metrics.average_wpm} WPM
                        </div>
                      </div>
                      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                        <div className="text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
                          Fillers / Min
                        </div>
                        <div className="mt-1 font-mono-tabular text-2xl font-semibold text-[var(--ink-primary)]">
                          {report.voice_delivery_metrics.fillers_per_minute.toFixed(1)}
                        </div>
                      </div>
                      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                        <div className="text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
                          Total Fillers
                        </div>
                        <div className="mt-1 font-mono-tabular text-2xl font-semibold text-[var(--ink-primary)]">
                          {report.voice_delivery_metrics.total_filler_count}
                        </div>
                      </div>
                      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                        <div className="text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
                          Long Silences (&gt;2.5s)
                        </div>
                        <div className="mt-1 font-mono-tabular text-2xl font-semibold text-[var(--ink-primary)]">
                          {report.voice_delivery_metrics.long_silences.length}
                        </div>
                      </div>
                    </div>

                    <p className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/50 px-4 py-3 text-sm text-[var(--ink-primary)]">
                      {report.voice_delivery_metrics.summary}
                    </p>
                  </CardContent>
                </Card>

                <div className="grid gap-6 lg:grid-cols-2">
                  <Card>
                    <CardHeader>
                      <CardTitle>Filler Breakdown</CardTitle>
                      <CardDescription>
                        Exact counts of vocal fillers and discourse markers.
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      {Object.keys(report.voice_delivery_metrics.filler_breakdown).length === 0 ? (
                        <p className="text-xs text-[var(--signal-green)]">
                          Zero filler words detected across core answers.
                        </p>
                      ) : (
                        <div className="flex flex-wrap gap-2">
                          {Object.entries(report.voice_delivery_metrics.filler_breakdown).map(
                            ([word, count]) => (
                              <div
                                key={word}
                                className="flex items-center gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-1.5 text-xs"
                              >
                                <span className="font-medium text-[var(--ink-primary)]">
                                  &ldquo;{word}&rdquo;
                                </span>
                                <span className="font-mono-tabular font-semibold text-[var(--accent-primary)]">
                                  ×{count}
                                </span>
                              </div>
                            ),
                          )}
                        </div>
                      )}
                    </CardContent>
                  </Card>

                  <Card>
                    <CardHeader>
                      <CardTitle>Pauses &amp; Rambling Flags</CardTitle>
                      <CardDescription>
                        Silences exceeding 2.5s and answers exceeding pacing targets.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-3">
                      {report.voice_delivery_metrics.long_silences.length === 0 &&
                      report.voice_delivery_metrics.rambling_turn_indices.length === 0 ? (
                        <p className="text-xs text-[var(--signal-green)]">
                          No extended silences or rambling turns flagged.
                        </p>
                      ) : (
                        <>
                          {report.voice_delivery_metrics.long_silences.map((silence, idx) => {
                            const turnIdx = Number(silence.turn_index ?? 0);
                            const startMs = Number(silence.start_ms ?? 0);
                            const durSec = (Number(silence.duration_ms ?? 0) / 1000).toFixed(1);
                            return (
                              <div
                                key={`${turnIdx}-${startMs}-${idx}`}
                                className="flex items-center justify-between rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs"
                              >
                                <span className="text-[var(--ink-primary)]">
                                  Turn {turnIdx} · {formatMs(startMs)} ({durSec}s silence)
                                </span>
                                {audioTurnIndexSet.has(turnIdx) ? (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      handleTabChange("transcript");
                                      requestAudioSeek(turnIdx, startMs);
                                    }}
                                    className="font-medium text-[var(--accent-primary)] hover:underline cursor-pointer"
                                  >
                                    Listen
                                  </button>
                                ) : null}
                              </div>
                            );
                          })}

                          {report.voice_delivery_metrics.rambling_turn_indices.length > 0 ? (
                            <div className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-3 py-2 text-xs text-[var(--signal-amber)]">
                              <span className="font-semibold">Rambling / Timed-Out Turns: </span>
                              {report.voice_delivery_metrics.rambling_turn_indices
                                .map((idx) => `Turn ${idx}`)
                                .join(", ")}
                            </div>
                          ) : null}
                        </>
                      )}
                    </CardContent>
                  </Card>
                </div>
              </>
            ) : (
              <Card>
                <CardContent className="p-6 text-sm text-[var(--ink-secondary)]">
                  No core voice delivery metrics were captured for this session.
                </CardContent>
              </Card>
            )}

            {/* Per-Question Timeout Diagnosis (where present) */}
            {report.question_evaluations.some((q) => q.timed_out && q.timeout_diagnosis) ? (
              <Card>
                <CardHeader>
                  <CardTitle>Timeout Diagnostics</CardTitle>
                  <CardDescription>
                    Pacing adjustments for questions where your answer exceeded the time limit.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {report.question_evaluations
                    .filter((q) => q.timed_out && q.timeout_diagnosis)
                    .map((q) => (
                      <div
                        key={q.question_index}
                        className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)]/70 p-4 text-xs"
                      >
                        <div className="font-semibold text-[var(--ink-primary)]">
                          Q{q.question_index + 1}: {q.question_text}
                        </div>
                        <p className="mt-1 leading-relaxed text-[var(--signal-amber)]">
                          {q.timeout_diagnosis}
                        </p>
                      </div>
                    ))}
                </CardContent>
              </Card>
            ) : null}
          </div>
        )}
      </div>
    </PageShell>
  );
}
