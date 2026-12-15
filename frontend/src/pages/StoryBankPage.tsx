import { Link } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function StoryBankPage({ user }: PageProps) {
  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /stories</Badge>
          <CardTitle className="mt-2">Personal Story Bank</CardTitle>
          <CardDescription>
            STAR behavioral anecdotes, theme/archetype tags, and 1-click capture arrive in Phase 5.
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
