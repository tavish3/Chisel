import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent } from "../components/ui/card";
import { Input } from "../components/ui/input";
import { presetsApi, sessionsApi } from "../lib/api";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

const ROUND_LABELS: Record<string, string> = {
  behavioral: "Behavioral",
  technical: "Technical",
  case_study: "Case Study",
  hr_culture: "HR & Culture",
};

export function HomePage({ user }: PageProps) {
  const navigate = useNavigate();
  const [topicInput, setTopicInput] = useState("");

  const { data: presetsData, isLoading: presetsLoading } = useQuery({
    queryKey: ["presets"],
    queryFn: presetsApi.list,
    staleTime: 5 * 60_000,
  });

  const { data: pausedData } = useQuery({
    queryKey: ["sessions", "paused"],
    queryFn: () => sessionsApi.list({ status: "paused", limit: 5 }),
  });

  const pausedSession = pausedData?.items[0] ?? null;

  const handleTopicSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const cleaned = topicInput.trim();
    if (cleaned) {
      navigate(`/setup?topic=${encodeURIComponent(cleaned)}`);
    } else {
      navigate("/setup");
    }
  };

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[820px] space-y-10 py-4">
        {pausedSession ? (
          <div
            data-testid="paused-session-banner"
            className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-5 py-3.5"
          >
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <Badge variant="warning">Paused Session</Badge>
                <span className="text-xs font-medium text-[var(--ink-secondary)]">
                  {ROUND_LABELS[pausedSession.round_type] ?? pausedSession.round_type} ·{" "}
                  {pausedSession.eval_mode === "coach" ? "Coach" : "Exam"}
                </span>
              </div>
              <p className="text-sm font-medium text-[var(--ink-primary)]">
                {pausedSession.title}
                {pausedData && pausedData.total > 1
                  ? ` (+${pausedData.total - 1} more paused)`
                  : ""}
              </p>
            </div>
            <Link to={`/session/${pausedSession.id}`}>
              <Button size="sm">Resume Session</Button>
            </Link>
          </div>
        ) : null}

        <section className="space-y-6 text-center">
          <div className="space-y-2">
            <p className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
              Interview Studio · {user.display_name}
            </p>
            <h1 className="font-editorial text-5xl leading-[1.08] text-[var(--ink-primary)]">
              What are we practicing today?
            </h1>
            <p className="mx-auto max-w-[560px] text-sm text-[var(--ink-secondary)]">
              Calibrate a focused mock round against your resume, target job description, or one
              of six curated studio presets.
            </p>
          </div>

          <form
            onSubmit={handleTopicSubmit}
            className="mx-auto flex max-w-[680px] flex-col gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 sm:flex-row"
          >
            <Input
              value={topicInput}
              onChange={(e) => setTopicInput(e.target.value)}
              placeholder="e.g., Senior Backend Engineer — distributed caching, SQL, reliability..."
              aria-label="Interview topic or target role"
              className="border-0 bg-transparent focus-visible:ring-0"
            />
            <Button type="submit" className="shrink-0">
              Configure Session
            </Button>
          </form>
        </section>

        <section className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="font-editorial text-2xl text-[var(--ink-primary)]">
              Curated Studio Presets
            </h2>
            <Link
              to="/setup"
              className="text-xs font-medium text-[var(--accent-primary)] hover:underline"
            >
              Custom calibration →
            </Link>
          </div>

          {presetsLoading ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {Array.from({ length: 6 }).map((_, idx) => (
                <div
                  key={idx}
                  className="h-28 animate-pulse rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)]"
                />
              ))}
            </div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {(presetsData?.presets ?? []).map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => navigate(`/setup?preset=${encodeURIComponent(preset.id)}`)}
                  className="group text-left cursor-pointer"
                >
                  <Card className="h-full transition-colors group-hover:border-[var(--ink-primary)]">
                    <CardContent className="flex h-full flex-col justify-between gap-3 p-5">
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent-primary)]">
                            {preset.name}
                          </span>
                          <Badge>{ROUND_LABELS[preset.round_type] ?? preset.round_type}</Badge>
                        </div>
                        <p className="text-xs leading-relaxed text-[var(--ink-secondary)]">
                          {preset.description}
                        </p>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-[var(--ink-secondary)]">
                        <span>Target: {preset.target_level.toUpperCase()}</span>
                        <span className="font-medium text-[var(--ink-primary)]">
                          Select preset →
                        </span>
                      </div>
                    </CardContent>
                  </Card>
                </button>
              ))}
            </div>
          )}
        </section>

        <section className="flex flex-wrap items-center justify-center gap-6 border-t border-[var(--border-hairline)] pt-6 text-xs text-[var(--ink-secondary)]">
          <Link to="/history" className="hover:text-[var(--ink-primary)]">
            Session Archive
          </Link>
          <Link to="/trends" className="hover:text-[var(--ink-primary)]">
            Trends &amp; Readiness
          </Link>
          <Link to="/stories" className="hover:text-[var(--ink-primary)]">
            Personal Story Bank
          </Link>
        </section>
      </div>
    </PageShell>
  );
}
