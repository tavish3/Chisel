import { Link, useParams } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function ReportPage({ user }: PageProps) {
  const { id } = useParams<{ id: string }>();

  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /session/{id}/report</Badge>
          <CardTitle className="mt-2">Diagnostic Report</CardTitle>
          <CardDescription>
            Evidence-backed rubric scores, annotated transcript, and voice delivery diagnostics
            arrive in Phases 3 and 4.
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
