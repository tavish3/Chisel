import { Link, useParams } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import type { User } from "../lib/types";

interface PageProps {
  user: User;
}

export function InterviewRoomPage({ user }: PageProps) {
  const { id } = useParams<{ id: string }>();

  return (
    <PageShell user={user}>
      <Card className="mx-auto max-w-[760px]">
        <CardHeader>
          <Badge>Route /session/{id}</Badge>
          <CardTitle className="mt-2">Live Interview Room</CardTitle>
          <CardDescription>
            Live Text Mode turn streaming, Coach feedback, and Voice Mode VAD/TTS arrive in Phases
            2 and 4.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex gap-3">
          <Link to={`/session/${id}/report`}>
            <Button variant="outline">View Report Stub</Button>
          </Link>
          <Link to="/">
            <Button variant="ghost">Back to Studio</Button>
          </Link>
        </CardContent>
      </Card>
    </PageShell>
  );
}
