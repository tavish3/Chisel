import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import { Pagination, usePaginationScroll } from "../components/ui/pagination";
import { cn } from "../components/ui/utils";
import { analyticsApi, checklistApi, dedupeRoleOptions, sessionsApi } from "../lib/api";
import type { EvalMode, RoundType, TrendDirection, User } from "../lib/types";

interface PageProps {
  user: User;
}

const PILLAR_COLORS = ["#C2412D", "#246A47", "#9A6315", "#161615", "#6B5B4D"];

const TREND_BADGE: Record<
  TrendDirection,
  { label: string; variant: "default" | "accent" | "success" | "warning" | "danger" }
> = {
  improving: { label: "Improving", variant: "success" },
  stable: { label: "Stable", variant: "default" },
  declining: { label: "Declining", variant: "danger" },
  insufficient_data: { label: "Insufficient Data", variant: "warning" },
};

const ROUND_LABELS: Record<RoundType, string> = {
  behavioral: "Behavioral",
  technical: "Technical",
  case_study: "Case Study",
  hr_culture: "HR & Culture",
};

function formatShortDate(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function ReadinessDial({
  score,
  examCount,
  direction,
  roleLabel,
}: {
  score: number | null;
  examCount: number;
  direction: TrendDirection;
  roleLabel: string;
}) {
  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  const pct = score !== null ? Math.max(0, Math.min(100, score)) : 0;
  const strokeDashoffset = circumference - (pct / 100) * circumference;
  const badge = TREND_BADGE[direction];

  return (
    <Card data-testid="readiness-card">
      <CardContent className="flex flex-col items-center gap-6 p-6 sm:flex-row sm:justify-between">
        <div className="flex items-center gap-6">
          <div className="relative flex h-32 w-32 shrink-0 items-center justify-center">
            <svg viewBox="0 0 128 128" className="h-32 w-32 -rotate-90">
              <circle
                cx="64"
                cy="64"
                r={radius}
                fill="none"
                stroke="#E5E0D6"
                strokeWidth="8"
              />
              {score !== null ? (
                <circle
                  cx="64"
                  cy="64"
                  r={radius}
                  fill="none"
                  stroke="#C2412D"
                  strokeWidth="8"
                  strokeLinecap="round"
                  strokeDasharray={circumference}
                  strokeDashoffset={strokeDashoffset}
                />
              ) : null}
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
              <span
                data-testid="readiness-score-value"
                className="font-editorial text-4xl leading-none text-[var(--ink-primary)]"
              >
                {score !== null ? score : "—"}
              </span>
              <span className="mt-1 font-mono-tabular text-[10px] uppercase tracking-wider text-[var(--ink-secondary)]">
                / 100
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
                Role Readiness (Exam Mode Only)
              </span>
              <Badge variant={badge.variant} data-testid="readiness-trend-badge">
                {badge.label}
              </Badge>
            </div>
            <h2 className="font-editorial text-2xl text-[var(--ink-primary)]">
              {roleLabel || "All Target Roles"}
            </h2>
            <p className="text-xs leading-relaxed text-[var(--ink-secondary)]">
              Weighted 60% last 3 Exam sessions + 40% all-time Exam average across{" "}
              <span className="font-mono-tabular font-semibold text-[var(--ink-primary)]">
                {examCount}
              </span>{" "}
              non-micro-drill Exam session{examCount === 1 ? "" : "s"}.
            </p>
          </div>
        </div>

        <Link to="/setup" className="shrink-0">
          <Button variant="outline" size="sm">
            Run Exam Mock
          </Button>
        </Link>
      </CardContent>
    </Card>
  );
}

const CHECKLIST_PAGE_SIZE = 10;

export function TrendsPage({ user }: PageProps) {
  const queryClient = useQueryClient();

  const [evalMode, setEvalMode] = useState<EvalMode>("exam");
  const [selectedRole, setSelectedRole] = useState("");
  const [roundType, setRoundType] = useState<RoundType | "">("");
  const [checklistPage, setChecklistPage] = useState(1);

  const { data: sessionsCatalog } = useQuery({
    queryKey: ["sessions", "roles-catalog"],
    queryFn: () => sessionsApi.list({ limit: 100 }),
    staleTime: 30_000,
  });

  const { data: checklist = [], isLoading: checklistLoading } = useQuery({
    queryKey: ["checklist", selectedRole],
    queryFn: () => checklistApi.list({ role: selectedRole || undefined }),
  });

  const availableRoles = useMemo(
    () =>
      dedupeRoleOptions([
        ...(sessionsCatalog?.items ?? []).map((s) => s.target_role),
        ...checklist.map((item) => item.target_role),
      ]),
    [sessionsCatalog?.items, checklist],
  );

  const { data: readiness } = useQuery({
    queryKey: ["analytics", "readiness", selectedRole],
    queryFn: () => analyticsApi.readiness({ role: selectedRole || undefined }),
  });

  const { data: trendsData, isLoading: trendsLoading } = useQuery({
    queryKey: ["analytics", "trends", evalMode, selectedRole, roundType],
    queryFn: () =>
      analyticsApi.trends({
        eval_mode: evalMode,
        role: selectedRole || undefined,
        round_type: roundType || undefined,
      }),
  });

  const toggleChecklistMutation = useMutation({
    mutationFn: ({ id, isCompleted }: { id: string; isCompleted: boolean }) =>
      checklistApi.update(id, isCompleted),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["checklist"] });
    },
  });

  const deleteChecklistMutation = useMutation({
    mutationFn: (id: string) => checklistApi.remove(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["checklist"] });
    },
  });

  const points = trendsData?.points ?? [];

  const overallChartData = useMemo(
    () =>
      points.map((pt, idx) => ({
        label: `${formatShortDate(pt.date)} #${idx + 1}`,
        date: formatShortDate(pt.date),
        overall_score: pt.overall_score,
        round: ROUND_LABELS[pt.round_type] ?? pt.round_type,
      })),
    [points],
  );

  const pillarNames = useMemo(() => {
    if (!roundType) return [];
    const set = new Set<string>();
    for (const pt of points) {
      if (pt.pillar_scores) {
        for (const name of Object.keys(pt.pillar_scores)) {
          set.add(name);
        }
      }
    }
    return Array.from(set);
  }, [points, roundType]);

  const pillarChartData = useMemo(() => {
    if (!roundType) return [];
    return points
      .filter((pt) => pt.pillar_scores !== null)
      .map((pt, idx) => ({
        label: `${formatShortDate(pt.date)} #${idx + 1}`,
        ...(pt.pillar_scores ?? {}),
      }));
  }, [points, roundType]);

  const pillarAverages = useMemo(() => {
    if (!roundType || pillarNames.length === 0) return [];
    return pillarNames.map((name) => {
      const vals = points
        .map((pt) => pt.pillar_scores?.[name])
        .filter((v): v is number => typeof v === "number");
      const avg = vals.length > 0 ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
      return { name, avg };
    });
  }, [points, roundType, pillarNames]);

  const voiceChartData = useMemo(
    () =>
      points
        .filter((pt) => pt.wpm !== null || pt.fillers_per_min !== null)
        .map((pt, idx) => ({
          label: `${formatShortDate(pt.date)} #${idx + 1}`,
          wpm: pt.wpm,
          fillers_per_min: pt.fillers_per_min,
        })),
    [points],
  );

  const completedChecklistCount = checklist.filter((i) => i.is_completed).length;
  const totalChecklistPages = Math.max(1, Math.ceil(checklist.length / CHECKLIST_PAGE_SIZE));
  const safeChecklistPage = Math.min(checklistPage, totalChecklistPages);
  const { requestScrollForPage, cancelPendingScroll } = usePaginationScroll(safeChecklistPage);
  const pagedChecklist = useMemo(
    () =>
      checklist.slice(
        (safeChecklistPage - 1) * CHECKLIST_PAGE_SIZE,
        safeChecklistPage * CHECKLIST_PAGE_SIZE,
      ),
    [checklist, safeChecklistPage],
  );

  useEffect(() => {
    if (checklistPage > totalChecklistPages) {
      setChecklistPage(totalChecklistPages);
    }
  }, [checklistPage, totalChecklistPages]);

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[1040px] space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-hairline)] pb-5">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
              Longitudinal Analytics
            </p>
            <h1 className="font-editorial text-4xl text-[var(--ink-primary)]">
              Trends &amp; Readiness
            </h1>
            <p className="mt-1 text-sm text-[var(--ink-secondary)]">
              Track Exam vs. Coach trajectories separately, inspect round pillars, and work through
              your prioritized study checklist.
            </p>
          </div>

          {/* Segmented Exam / Coach Toggle */}
          <div
            role="group"
            aria-label="Evaluation mode filter"
            className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1"
          >
            <button
              type="button"
              onClick={() => setEvalMode("exam")}
              className={cn(
                "rounded px-4 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                evalMode === "exam"
                  ? "border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
              )}
            >
              Exam Mode
            </button>
            <button
              type="button"
              onClick={() => setEvalMode("coach")}
              className={cn(
                "rounded px-4 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                evalMode === "coach"
                  ? "border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
              )}
            >
              Coach Mode
            </button>
          </div>
        </div>

        {/* Filters Row */}
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ink-secondary)]">Target Role Filter</span>
            <select
              aria-label="Filter trends by role"
              value={selectedRole}
              onChange={(e) => {
                setSelectedRole(e.target.value);
                cancelPendingScroll();
                setChecklistPage(1);
              }}
              className="h-9 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
            >
              <option value="">All Target Roles</option>
              {availableRoles.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </label>

          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ink-secondary)]">
              Round Type (Required for Pillar Breakdown)
            </span>
            <select
              aria-label="Filter trends by round type"
              value={roundType}
              onChange={(e) => setRoundType(e.target.value as RoundType | "")}
              className="h-9 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
            >
              <option value="">All Rounds (Overall &amp; Voice Only)</option>
              <option value="behavioral">Behavioral</option>
              <option value="technical">Technical</option>
              <option value="case_study">Case Study</option>
              <option value="hr_culture">HR &amp; Culture</option>
            </select>
          </label>
        </div>

        {/* Role Readiness Dial (Exam Mode Only) */}
        <ReadinessDial
          score={readiness?.readiness_score ?? null}
          examCount={readiness?.exam_session_count ?? 0}
          direction={readiness?.trend_direction ?? "insufficient_data"}
          roleLabel={selectedRole}
        />

        {evalMode === "coach" ? (
          <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/70 px-4 py-2.5 text-xs text-[var(--ink-secondary)]">
            Showing <span className="font-semibold text-[var(--ink-primary)]">Coach Mode</span>{" "}
            session charts below. Coach sessions are strictly segregated from Exam trendlines and
            Role Readiness scoring.
          </div>
        ) : null}

        {/* Overall Score Chart */}
        <Card>
          <CardHeader>
            <CardTitle>
              Overall Score Trajectory ({evalMode === "exam" ? "Exam" : "Coach"})
            </CardTitle>
            <CardDescription>
              Non-micro-drill completed and partial sessions ordered chronologically.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {trendsLoading ? (
              <div className="flex h-[240px] items-center justify-center text-xs text-[var(--ink-secondary)]">
                Loading trend data...
              </div>
            ) : overallChartData.length === 0 ? (
              <div className="flex h-[200px] items-center justify-center text-xs text-[var(--ink-secondary)]">
                No {evalMode} sessions match these filters yet.
              </div>
            ) : (
              <div className="h-[240px] w-full">
                <ResponsiveContainer width="100%" height={240}>
                  <LineChart data={overallChartData} margin={{ top: 8, right: 16, left: -12, bottom: 4 }}>
                    <CartesianGrid stroke="#E5E0D6" strokeDasharray="3 3" />
                    <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5C5A54" }} />
                    <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "#5C5A54" }} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#FFFFFF",
                        borderColor: "#E5E0D6",
                        fontSize: "12px",
                      }}
                    />
                    <Line
                      type="monotone"
                      dataKey="overall_score"
                      name="Overall Score"
                      stroke="#C2412D"
                      strokeWidth={2}
                      dot={{ r: 4, fill: "#C2412D" }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Pillar Score Averages (Requires round_type) */}
        <Card data-testid="pillar-trends-card">
          <CardHeader>
            <CardTitle>Pillar Score Averages</CardTitle>
            <CardDescription>
              {roundType
                ? `Five ${ROUND_LABELS[roundType]} rubric pillars tracked across sessions (0–10).`
                : "Select a specific Round Type above to inspect the 5 rubric pillars."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {!roundType ? (
              <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-4 py-6 text-center text-xs text-[var(--ink-secondary)]">
                Round Type is set to <span className="font-semibold">All Rounds</span>. Because
                Behavioral, Technical, Case Study, and HR rounds grade distinct rubric pillars,
                select a specific round above to plot pillar score averages.
              </div>
            ) : pillarChartData.length === 0 ? (
              <div className="py-8 text-center text-xs text-[var(--ink-secondary)]">
                No {ROUND_LABELS[roundType]} {evalMode} sessions with rubric pillars yet.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap gap-2">
                  {pillarAverages.map((item, idx) => (
                    <div
                      key={item.name}
                      className="flex items-center gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-1.5 text-xs"
                    >
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: PILLAR_COLORS[idx % PILLAR_COLORS.length] }}
                      />
                      <span className="text-[var(--ink-primary)]">{item.name}</span>
                      <span className="font-mono-tabular font-semibold text-[var(--ink-primary)]">
                        {item.avg.toFixed(1)}
                      </span>
                    </div>
                  ))}
                </div>
                <div className="h-[260px] w-full">
                  <ResponsiveContainer width="100%" height={260}>
                    <LineChart
                      data={pillarChartData}
                      margin={{ top: 8, right: 16, left: -12, bottom: 4 }}
                    >
                      <CartesianGrid stroke="#E5E0D6" strokeDasharray="3 3" />
                      <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <YAxis domain={[0, 10]} tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#FFFFFF",
                          borderColor: "#E5E0D6",
                          fontSize: "12px",
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      {pillarNames.map((name, idx) => (
                        <Line
                          key={name}
                          type="monotone"
                          dataKey={name}
                          stroke={PILLAR_COLORS[idx % PILLAR_COLORS.length]}
                          strokeWidth={2}
                          dot={{ r: 3 }}
                        />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </>
            )}
          </CardContent>
        </Card>

        {/* Voice Pacing & Fillers */}
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Speaking Pace (WPM)</CardTitle>
              <CardDescription>Voice sessions target 115–165 WPM conversational pace.</CardDescription>
            </CardHeader>
            <CardContent>
              {voiceChartData.length === 0 ? (
                <div className="flex h-[200px] items-center justify-center text-xs text-[var(--ink-secondary)]">
                  No Voice Mode delivery metrics in this filter yet.
                </div>
              ) : (
                <div className="h-[220px] w-full">
                  <ResponsiveContainer width="100%" height={220}>
                    <LineChart
                      data={voiceChartData}
                      margin={{ top: 8, right: 16, left: -12, bottom: 4 }}
                    >
                      <CartesianGrid stroke="#E5E0D6" strokeDasharray="3 3" />
                      <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <YAxis tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#FFFFFF",
                          borderColor: "#E5E0D6",
                          fontSize: "12px",
                        }}
                      />
                      <ReferenceLine y={115} stroke="#246A47" strokeDasharray="4 4" />
                      <ReferenceLine y={165} stroke="#246A47" strokeDasharray="4 4" />
                      <Line
                        type="monotone"
                        dataKey="wpm"
                        name="WPM"
                        stroke="#161615"
                        strokeWidth={2}
                        dot={{ r: 4 }}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Filler Rate (Fillers / min)</CardTitle>
              <CardDescription>Lower filler frequency reflects crisper delivery.</CardDescription>
            </CardHeader>
            <CardContent>
              {voiceChartData.length === 0 ? (
                <div className="flex h-[200px] items-center justify-center text-xs text-[var(--ink-secondary)]">
                  No Voice Mode filler metrics in this filter yet.
                </div>
              ) : (
                <div className="h-[220px] w-full">
                  <ResponsiveContainer width="100%" height={220}>
                    <LineChart
                      data={voiceChartData}
                      margin={{ top: 8, right: 16, left: -12, bottom: 4 }}
                    >
                      <CartesianGrid stroke="#E5E0D6" strokeDasharray="3 3" />
                      <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <YAxis tick={{ fontSize: 11, fill: "#5C5A54" }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#FFFFFF",
                          borderColor: "#E5E0D6",
                          fontSize: "12px",
                        }}
                      />
                      <Line
                        type="monotone"
                        dataKey="fillers_per_min"
                        name="Fillers / min"
                        stroke="#9A6315"
                        strokeWidth={2}
                        dot={{ r: 4 }}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Interactive Study Checklist */}
        <Card data-testid="study-checklist-card">
          <CardHeader className="flex flex-row items-center justify-between border-b border-[var(--border-hairline)] pb-4">
            <div>
              <CardTitle>Role Study Checklist</CardTitle>
              <CardDescription>
                Deduplicated high-leverage prep items synthesized from your session reports.
              </CardDescription>
            </div>
            <Badge className="font-mono-tabular">
              {completedChecklistCount}/{checklist.length} done
            </Badge>
          </CardHeader>

          <CardContent className="p-0">
            {checklistLoading ? (
              <div className="p-6 text-center text-xs text-[var(--ink-secondary)]">
                Loading study checklist...
              </div>
            ) : checklist.length === 0 ? (
              <div className="p-8 text-center text-xs text-[var(--ink-secondary)]">
                No study checklist items yet. Complete an interview to generate tailored study items.
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]">
                {pagedChecklist.map((item) => (
                  <div
                    key={item.id}
                    data-testid={`checklist-item-${item.id}`}
                    className="flex items-start justify-between gap-4 px-6 py-3.5"
                  >
                    <label className="flex flex-1 cursor-pointer items-start gap-3">
                      <input
                        type="checkbox"
                        checked={item.is_completed}
                        onChange={(e) =>
                          toggleChecklistMutation.mutate({
                            id: item.id,
                            isCompleted: e.target.checked,
                          })
                        }
                        className="mt-1 h-4 w-4 accent-[var(--accent-primary)] cursor-pointer"
                      />
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge>{item.topic}</Badge>
                          <span className="text-[11px] text-[var(--ink-secondary)]">
                            {item.target_role}
                          </span>
                        </div>
                        <p
                          className={cn(
                            "text-sm leading-relaxed",
                            item.is_completed
                              ? "line-through text-[var(--ink-secondary)]"
                              : "text-[var(--ink-primary)]",
                          )}
                        >
                          {item.action_item}
                        </p>
                      </div>
                    </label>

                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={deleteChecklistMutation.isPending}
                      onClick={() => deleteChecklistMutation.mutate(item.id)}
                      className="shrink-0 text-xs text-[var(--ink-secondary)] hover:text-[var(--signal-red)]"
                    >
                      Remove
                    </Button>
                  </div>
                ))}
              </div>
            )}
            <Pagination
              page={safeChecklistPage}
              totalPages={totalChecklistPages}
              onPageChange={(nextPage) => {
                requestScrollForPage(nextPage);
                setChecklistPage(nextPage);
              }}
              labelPrefix={`${checklist.length} items`}
              className="border-t border-[var(--border-hairline)] px-6 py-3"
            />
          </CardContent>
        </Card>
      </div>
    </PageShell>
  );
}
