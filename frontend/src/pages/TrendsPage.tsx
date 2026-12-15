import { Link } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function TrendsPage({ user }: PageProps) {
  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /trends</Badge>
          <CardTitle className="mt-2">Trends & Readiness</CardTitle>
          <CardDescription>
            Exam vs. Coach progress trends, Role Readiness Score, and Study Checklist arrive in
            Phase 5.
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
