import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, useNavigate } from "react-router-dom";

import { authApi } from "../../lib/api";
import { clearUserSessionCache } from "../../lib/queryCache";
import type { User } from "../../lib/types";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { cn } from "../ui/utils";
import { BrandMark } from "./BrandMark";

interface TopNavProps {
  user: User;
}

const navItems = [
  { to: "/", label: "Studio", end: true },
  { to: "/setup", label: "New Session", end: false },
  { to: "/history", label: "History", end: false },
  { to: "/trends", label: "Trends", end: false },
  { to: "/stories", label: "Story Bank", end: false },
];

export function TopNav({ user }: TopNavProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const logoutMutation = useMutation({
    mutationFn: () => authApi.logout(),
    onSuccess: () => {
      clearUserSessionCache(queryClient);
      queryClient.setQueryData(["auth", "me"], null);
      navigate("/login", { replace: true });
    },
  });

  return (
    <header className="sticky top-0 z-30 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]/95 backdrop-blur-xs">
      <div className="mx-auto flex h-16 max-w-[1120px] items-center justify-between px-6">
        <div className="flex items-center gap-8">
          <Link to="/" className="focus-visible:outline-none">
            <BrandMark size="sm" />
          </Link>

          <nav aria-label="Primary" className="hidden items-center gap-1 md:flex">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "rounded-md px-3 py-1.5 text-sm transition-colors",
                    isActive
                      ? "bg-[var(--bg-subtle)] font-medium text-[var(--ink-primary)]"
                      : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:bg-[var(--bg-subtle)]/60",
                  )
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2 text-sm text-[var(--ink-secondary)]">
            <span className="font-medium text-[var(--ink-primary)]" data-testid="nav-user-name">
              {user.display_name}
            </span>
            {user.is_demo ? <Badge variant="accent">Demo</Badge> : null}
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => logoutMutation.mutate()}
            disabled={logoutMutation.isPending}
          >
            {logoutMutation.isPending ? "Signing out..." : "Sign out"}
          </Button>
        </div>
      </div>
    </header>
  );
}
