import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import { Input } from "../components/ui/input";
import { Pagination, usePaginationScroll } from "../components/ui/pagination";
import { dedupeRoleOptions, sessionsApi } from "../lib/api";
import { unlockSharedAudioGesture } from "../lib/audio/audioPlayer";
import type {
  EvalMode,
  Modality,
  RetakeType,
  RoundType,
  SessionStatus,
  SessionSummary,
  User,
} from "../lib/types";

interface PageProps {
  user: User;
}

const ROUND_LABELS: Record<string, string> = {
  behavioral: "Behavioral",
  technical: "Technical",
  case_study: "Case Study",
  hr_culture: "HR & Culture",
};

const RETAKE_LABELS: Record<string, string> = {
  polish: "Polish",
  transfer: "Transfer",
  micro_drill: "Micro-Drill",
};

const STATUS_BADGE: Record<
  SessionStatus,
  { label: string; variant: "default" | "accent" | "success" | "warning" | "danger" }
> = {
  setup: { label: "Setup", variant: "default" },
  in_progress: { label: "In Progress", variant: "accent" },
  paused: { label: "Paused", variant: "warning" },
  evaluating: { label: "Evaluating", variant: "accent" },
  completed: { label: "Completed", variant: "success" },
  partial: { label: "Partial", variant: "warning" },
  failed: { label: "Failed", variant: "danger" },
};

const PAGE_SIZE = 10;

function formatDate(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function selectClasses() {
  return (
    "h-9 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] " +
    "px-2.5 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
  );
}

export function HistoryPage({ user }: PageProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [roleFilter, setRoleFilter] = useState("");
  const [roundFilter, setRoundFilter] = useState<RoundType | "">("");
  const [modalityFilter, setModalityFilter] = useState<Modality | "">("");
  const [evalModeFilter, setEvalModeFilter] = useState<EvalMode | "">("");
  const [statusFilter, setStatusFilter] = useState<SessionStatus | "">("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);

  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: roleCatalog } = useQuery({
    queryKey: ["sessions", "roles-catalog"],
    queryFn: () => sessionsApi.list({ limit: 100 }),
    staleTime: 30_000,
  });

  const availableRoles = useMemo(
    () => dedupeRoleOptions((roleCatalog?.items ?? []).map((item) => item.target_role)),
    [roleCatalog?.items],
  );

  const { data, isLoading, isPlaceholderData, error } = useQuery({
    queryKey: [
      "sessions",
      "archive",
      roleFilter,
      roundFilter,
      modalityFilter,
      evalModeFilter,
      statusFilter,
      dateFrom,
      dateTo,
      page,
    ],
    queryFn: () =>
      sessionsApi.list({
        role: roleFilter || undefined,
        round_type: roundFilter || undefined,
        modality: modalityFilter || undefined,
        eval_mode: evalModeFilter || undefined,
        status: statusFilter || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        page,
        limit: PAGE_SIZE,
      }),
    placeholderData: keepPreviousData,
  });

  const deleteMutation = useMutation({
    mutationFn: (sessionId: string) => sessionsApi.remove(sessionId),
    onSuccess: () => {
      setConfirmDeleteId(null);
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
      void queryClient.invalidateQueries({ queryKey: ["analytics"] });
      void queryClient.invalidateQueries({ queryKey: ["checklist"] });
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Could not delete session.");
    },
  });

  const retakeMutation = useMutation({
    mutationFn: ({
      session,
      retakeType,
    }: {
      session: SessionSummary;
      retakeType: RetakeType;
    }) => {
      if (session.modality === "voice") {
        unlockSharedAudioGesture();
      }
      return sessionsApi.retake(session.id, { retake_type: retakeType });
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/session/${created.session_id}`);
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Could not start retake session.");
    },
  });

  const hasFilters = Boolean(
    roleFilter ||
      roundFilter ||
      modalityFilter ||
      evalModeFilter ||
      statusFilter ||
      dateFrom ||
      dateTo,
  );

  const hasSettledData = Boolean(data) && !isPlaceholderData && !error;
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const items = data?.items ?? [];
  const safePage = hasSettledData ? Math.min(page, totalPages) : page;

  const { requestScrollForPage, cancelPendingScroll } = usePaginationScroll(
    safePage,
    hasSettledData && page <= totalPages,
  );

  const resetFilters = () => {
    cancelPendingScroll();
    setConfirmDeleteId(null);
    setRoleFilter("");
    setRoundFilter("");
    setModalityFilter("");
    setEvalModeFilter("");
    setStatusFilter("");
    setDateFrom("");
    setDateTo("");
    setPage(1);
  };

  const applyFilterChange = <T,>(setter: (value: T) => void) => (value: T) => {
    cancelPendingScroll();
    setConfirmDeleteId(null);
    setter(value);
    setPage(1);
  };

  const handlePageChange = (nextPage: number) => {
    setConfirmDeleteId(null);
    requestScrollForPage(nextPage);
    setPage(nextPage);
  };

  useEffect(() => {
    if (hasSettledData && page > totalPages) {
      setPage(totalPages);
    }
  }, [hasSettledData, page, totalPages]);

  useEffect(() => {
    if (error) {
      cancelPendingScroll();
    }
  }, [error, cancelPendingScroll]);

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[1040px] space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-hairline)] pb-5">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
              Archive &amp; Retakes
            </p>
            <h1 className="font-editorial text-4xl text-[var(--ink-primary)]">Session Archive</h1>
            <p className="mt-1 text-sm text-[var(--ink-secondary)]">
              Filter past mocks, inspect diagnostic reports, launch retakes, or remove old runs.
            </p>
          </div>
          <Link to="/setup">
            <Button>New Practice Session</Button>
          </Link>
        </div>

        {/* Filter Bar */}
        <Card>
          <CardContent className="space-y-4 p-5">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Role</span>
                <select
                  aria-label="Filter by role"
                  value={roleFilter}
                  onChange={(e) => applyFilterChange(setRoleFilter)(e.target.value)}
                  className={selectClasses()}
                >
                  <option value="">All Roles</option>
                  {availableRoles.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Round Type</span>
                <select
                  aria-label="Filter by round type"
                  value={roundFilter}
                  onChange={(e) => applyFilterChange(setRoundFilter)(e.target.value as RoundType | "")}
                  className={selectClasses()}
                >
                  <option value="">All Rounds</option>
                  <option value="behavioral">Behavioral</option>
                  <option value="technical">Technical</option>
                  <option value="case_study">Case Study</option>
                  <option value="hr_culture">HR &amp; Culture</option>
                </select>
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Modality</span>
                <select
                  aria-label="Filter by modality"
                  value={modalityFilter}
                  onChange={(e) => applyFilterChange(setModalityFilter)(e.target.value as Modality | "")}
                  className={selectClasses()}
                >
                  <option value="">Voice &amp; Text</option>
                  <option value="voice">Voice Mode</option>
                  <option value="text">Text Mode</option>
                </select>
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Eval Mode</span>
                <select
                  aria-label="Filter by eval mode"
                  value={evalModeFilter}
                  onChange={(e) => applyFilterChange(setEvalModeFilter)(e.target.value as EvalMode | "")}
                  className={selectClasses()}
                >
                  <option value="">Exam &amp; Coach</option>
                  <option value="exam">Exam Mode</option>
                  <option value="coach">Coach Mode</option>
                </select>
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Status</span>
                <select
                  aria-label="Filter by status"
                  value={statusFilter}
                  onChange={(e) => applyFilterChange(setStatusFilter)(e.target.value as SessionStatus | "")}
                  className={selectClasses()}
                >
                  <option value="">All Statuses</option>
                  <option value="completed">Completed</option>
                  <option value="partial">Partial</option>
                  <option value="paused">Paused</option>
                  <option value="in_progress">In Progress</option>
                  <option value="evaluating">Evaluating</option>
                  <option value="failed">Failed</option>
                  <option value="setup">Setup</option>
                </select>
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Date From</span>
                <Input
                  type="date"
                  aria-label="Date from"
                  value={dateFrom}
                  onChange={(e) => applyFilterChange(setDateFrom)(e.target.value)}
                  className="h-9 text-xs"
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Date To</span>
                <Input
                  type="date"
                  aria-label="Date to"
                  value={dateTo}
                  onChange={(e) => applyFilterChange(setDateTo)(e.target.value)}
                  className="h-9 text-xs"
                />
              </label>

              <div className="flex items-end">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-9 w-full"
                  disabled={!hasFilters}
                  onClick={resetFilters}
                >
                  Reset Filters
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>

        {actionError ? (
          <div className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-4 py-3 text-xs text-[var(--signal-red)]">
            {actionError}
          </div>
        ) : null}

        {/* Archive List */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between border-b border-[var(--border-hairline)] pb-4">
            <div>
              <CardTitle>Recorded Sessions</CardTitle>
              <CardDescription>
                <span className="font-mono-tabular">{total}</span> matching session
                {total === 1 ? "" : "s"}
              </CardDescription>
            </div>
          </CardHeader>

          <CardContent className="p-0">
            {isLoading ? (
              <div className="p-8 text-center text-sm text-[var(--ink-secondary)]">
                Loading session archive...
              </div>
            ) : error ? (
              <div className="p-8 text-center text-sm text-[var(--signal-red)]">
                Failed to load sessions.
              </div>
            ) : items.length === 0 ? (
              <div className="space-y-3 p-10 text-center">
                <p className="text-sm text-[var(--ink-secondary)]">
                  {hasFilters
                    ? "No sessions match the current filters."
                    : "You have not recorded any interview sessions yet."}
                </p>
                {hasFilters ? (
                  <Button variant="outline" size="sm" onClick={resetFilters}>
                    Clear Filters
                  </Button>
                ) : (
                  <Link to="/setup">
                    <Button size="sm">Start Your First Interview</Button>
                  </Link>
                )}
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]">
                {items.map((item) => {
                  const statusCfg = STATUS_BADGE[item.status] ?? {
                    label: item.status,
                    variant: "default" as const,
                  };
                  const isLive =
                    item.status === "setup" ||
                    item.status === "in_progress" ||
                    item.status === "paused";
                  const canRetake =
                    (item.status === "completed" || item.status === "partial") &&
                    item.overall_score !== null &&
                    item.attempted_core_questions >= 1 &&
                    item.retake_type !== "micro_drill";
                  const primaryHref = isLive
                    ? `/session/${item.id}`
                    : `/session/${item.id}/report`;

                  return (
                    <div
                      key={item.id}
                      data-testid={`history-row-${item.id}`}
                      className="flex flex-col gap-4 px-6 py-4 transition-colors hover:bg-[var(--bg-canvas)]/60 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <Link
                            to={primaryHref}
                            className="truncate text-base font-semibold text-[var(--ink-primary)] hover:text-[var(--accent-primary)]"
                          >
                            {item.title}
                          </Link>
                          <Badge variant={statusCfg.variant}>{statusCfg.label}</Badge>
                          <Badge variant={item.eval_mode === "coach" ? "accent" : "default"}>
                            {item.eval_mode === "coach" ? "Coach" : "Exam"}
                          </Badge>
                          <Badge>{ROUND_LABELS[item.round_type] ?? item.round_type}</Badge>
                          <Badge>{item.modality === "voice" ? "Voice" : "Text"}</Badge>
                          {item.retake_type ? (
                            <Badge variant="accent">
                              {RETAKE_LABELS[item.retake_type] ?? item.retake_type}
                            </Badge>
                          ) : null}
                        </div>

                        <p className="text-xs text-[var(--ink-secondary)]">
                          <span>{item.target_role}</span>
                          <span className="mx-1.5">·</span>
                          <span className="font-mono-tabular">{formatDate(item.created_at)}</span>
                          <span className="mx-1.5">·</span>
                          <span className="font-mono-tabular">
                            {item.attempted_core_questions} core Q
                            {item.attempted_core_questions === 1 ? "" : "s"}
                          </span>
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2.5 sm:shrink-0">
                        {item.overall_score !== null ? (
                          <div className="mr-2 text-right">
                            <span className="font-editorial text-2xl leading-none text-[var(--ink-primary)]">
                              {item.letter_grade ?? "—"}
                            </span>
                            <span className="mx-1 text-xs text-[var(--ink-secondary)]">·</span>
                            <span className="font-mono-tabular text-sm font-semibold text-[var(--ink-primary)]">
                              {item.overall_score}/100
                            </span>
                          </div>
                        ) : null}

                        <Link to={primaryHref}>
                          <Button variant="outline" size="sm">
                            {isLive ? (item.status === "paused" ? "Resume" : "Open Room") : "View Report"}
                          </Button>
                        </Link>

                        {canRetake ? (
                          <>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={retakeMutation.isPending}
                              onClick={() =>
                                retakeMutation.mutate({ session: item, retakeType: "polish" })
                              }
                            >
                              Polish
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={retakeMutation.isPending}
                              onClick={() =>
                                retakeMutation.mutate({ session: item, retakeType: "transfer" })
                              }
                            >
                              Transfer
                            </Button>
                          </>
                        ) : null}

                        {confirmDeleteId === item.id ? (
                          <div className="flex items-center gap-1.5">
                            <Button
                              variant="primary"
                              size="sm"
                              disabled={deleteMutation.isPending}
                              onClick={() => deleteMutation.mutate(item.id)}
                            >
                              {deleteMutation.isPending ? "Deleting..." : "Confirm"}
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setConfirmDeleteId(null)}
                            >
                              Cancel
                            </Button>
                          </div>
                        ) : (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setConfirmDeleteId(item.id)}
                            className="text-[var(--signal-red)] hover:bg-[var(--signal-red-bg)] hover:text-[var(--signal-red)]"
                          >
                            Delete
                          </Button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Pagination */}
        <Pagination page={safePage} totalPages={totalPages} onPageChange={handlePageChange} />
      </div>
    </PageShell>
  );
}
