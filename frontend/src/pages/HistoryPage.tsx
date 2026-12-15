import { Link } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function HistoryPage({ user }: PageProps) {
  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /history</Badge>
          <CardTitle className="mt-2">Session Archive</CardTitle>
          <CardDescription>
            Filterable interview history, drill-down reports, and cascade delete arrive in Phase 5.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Link to="/">
            <Button variant="outline">Back to Studio Hub</Button>
          </Link>
        </CardContent>
      </Card>
    </PageShell>
  );
}
