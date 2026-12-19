import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";

import { BrandMark } from "../components/layout/BrandMark";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { ApiError, authApi } from "../lib/api";
import { clearUserSessionCache } from "../lib/queryCache";

type AuthMode = "login" | "register";

export function LoginPage() {
  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const onAuthSuccess = (user: Awaited<ReturnType<typeof authApi.login>>) => {
    clearUserSessionCache(queryClient);
    queryClient.setQueryData(["auth", "me"], user);
    navigate("/", { replace: true });
  };

  const loginMutation = useMutation({
    mutationFn: authApi.login,
    onSuccess: onAuthSuccess,
    onError: (err) => {
      setErrorMessage(err instanceof ApiError ? err.message : "Unable to sign in.");
    },
  });

  const registerMutation = useMutation({
    mutationFn: authApi.register,
    onSuccess: onAuthSuccess,
    onError: (err) => {
      setErrorMessage(err instanceof ApiError ? err.message : "Unable to create account.");
    },
  });

  const demoMutation = useMutation({
    mutationFn: authApi.demo,
    onSuccess: onAuthSuccess,
    onError: (err) => {
      setErrorMessage(err instanceof ApiError ? err.message : "Unable to enter Demo Studio.");
    },
  });

  const isBusy = loginMutation.isPending || registerMutation.isPending || demoMutation.isPending;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorMessage(null);
    if (mode === "login") {
      loginMutation.mutate({ email, password });
    } else {
      registerMutation.mutate({ email, password, display_name: displayName });
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg-canvas)] px-6 py-12">
      <div className="grid w-full max-w-[880px] overflow-hidden rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] md:grid-cols-[1.05fr_1fr]">
        <div className="flex flex-col justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-8 md:border-b-0 md:border-r md:p-10">
          <div>
            <BrandMark size="lg" />
            <h1 className="mt-8 font-editorial text-4xl leading-[1.1] text-[var(--ink-primary)]">
              Sharpen your answers before the room.
            </h1>
            <p className="mt-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
              Practice realistic technical, behavioral, and case interviews in voice or text—then
              review evidence-backed rubric critiques, rewrites in your own voice, and readiness
              trends.
            </p>
          </div>

          <div className="mt-10 border-t border-[var(--border-hairline)] pt-5">
            <p className="font-mono-tabular text-xs uppercase tracking-wider text-[var(--ink-secondary)]">
              Editorial Studio · Local Container Stack
            </p>
          </div>
        </div>

        <div className="p-8 md:p-10">
          <div className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setErrorMessage(null);
              }}
              className={`rounded px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                mode === "login"
                  ? "bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setErrorMessage(null);
              }}
              className={`rounded px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                mode === "register"
                  ? "bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            {mode === "register" ? (
              <div className="space-y-1.5">
                <Label htmlFor="display_name">Display Name</Label>
                <Input
                  id="display_name"
                  type="text"
                  required
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Alex Mercer"
                />
              </div>
            ) : null}

            <div className="space-y-1.5">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                required
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
              />
            </div>

            {errorMessage ? (
              <div
                role="alert"
                className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-3 py-2 text-xs text-[var(--signal-red)]"
              >
                {errorMessage}
              </div>
            ) : null}

            <Button type="submit" className="w-full" size="lg" disabled={isBusy}>
              {mode === "login"
                ? loginMutation.isPending
                  ? "Signing in..."
                  : "Sign In"
                : registerMutation.isPending
                  ? "Creating account..."
                  : "Create Account"}
            </Button>
          </form>

          <div className="my-6 flex items-center gap-3">
            <div className="h-px flex-1 bg-[var(--border-hairline)]" />
            <span className="text-xs uppercase tracking-wider text-[var(--ink-secondary)]">or</span>
            <div className="h-px flex-1 bg-[var(--border-hairline)]" />
          </div>

          <Button
            type="button"
            variant="outline"
            size="lg"
            className="w-full"
            disabled={isBusy}
            onClick={() => {
              setErrorMessage(null);
              demoMutation.mutate();
            }}
          >
            {demoMutation.isPending ? "Entering Demo Studio..." : "Enter Demo Studio"}
          </Button>
        </div>
      </div>
    </div>
  );
}
