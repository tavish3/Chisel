import { Link } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function HomePage({ user }: PageProps) {
  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[780px] space-y-6">
        <div className="space-y-2">
          <Badge>Studio Hub</Badge>
          <h1 className="font-editorial text-4xl text-[var(--ink-primary)]">
            What are we practicing today?
          </h1>
          <p className="text-sm text-[var(--ink-secondary)]">
            Welcome to your interview studio, {user.display_name}. Phase 1 foundation is active.
          </p>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Studio Navigation</CardTitle>
            <CardDescription>
              All core studio routes are mounted and protected behind session authentication.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-3">
            <Link to="/setup">
              <Button>Configure Interview</Button>
            </Link>
            <Link to="/history">
              <Button variant="outline">Session Archive</Button>
            </Link>
            <Link to="/trends">
              <Button variant="outline">Trends & Readiness</Button>
            </Link>
            <Link to="/stories">
              <Button variant="outline">Personal Story Bank</Button>
            </Link>
          </CardContent>
        </Card>
      </div>
    </PageShell>
  );
}
