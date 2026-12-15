import { Link } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function SetupPage({ user }: PageProps) {
  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /setup</Badge>
          <CardTitle className="mt-2">Session Calibration</CardTitle>
          <CardDescription>
            Resume parsing, role context, round selection, persona, and modality calibration arrive
            in Phase 2.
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
