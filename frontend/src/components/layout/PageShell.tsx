import type { ReactNode } from "react";

import type { User } from "../../lib/types";
import { TopNav } from "./TopNav";

interface PageShellProps {
  user: User;
  children: ReactNode;
}

export function PageShell({ user, children }: PageShellProps) {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <TopNav user={user} />
      <main className="mx-auto max-w-[1120px] px-6 py-10">{children}</main>
    </div>
  );
}
