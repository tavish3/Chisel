import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { authApi } from "./lib/api";
import type { User } from "./lib/types";

const HistoryPage = lazy(() =>
  import("./pages/HistoryPage").then((m) => ({ default: m.HistoryPage })),
);
const HomePage = lazy(() => import("./pages/HomePage").then((m) => ({ default: m.HomePage })));
const InterviewRoomPage = lazy(() =>
  import("./pages/InterviewRoomPage").then((m) => ({ default: m.InterviewRoomPage })),
);
const LoginPage = lazy(() =>
  import("./pages/LoginPage").then((m) => ({ default: m.LoginPage })),
);
const ReportPage = lazy(() =>
  import("./pages/ReportPage").then((m) => ({ default: m.ReportPage })),
);
const SetupPage = lazy(() =>
  import("./pages/SetupPage").then((m) => ({ default: m.SetupPage })),
);
const StoryBankPage = lazy(() =>
  import("./pages/StoryBankPage").then((m) => ({ default: m.StoryBankPage })),
);
const TrendsPage = lazy(() =>
  import("./pages/TrendsPage").then((m) => ({ default: m.TrendsPage })),
);

function LoadingStudio() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg-canvas)] text-sm text-[var(--ink-secondary)]">
      Loading studio...
    </div>
  );
}

function AuthGuard({
  user,
  isLoading,
  render,
}: {
  user: User | undefined;
  isLoading: boolean;
  render: (authedUser: User) => React.ReactNode;
}) {
  if (isLoading) {
    return <LoadingStudio />;
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  return <>{render(user)}</>;
}

export function App() {
  const { data: user, isLoading } = useQuery({
    queryKey: ["auth", "me"],
    queryFn: authApi.me,
    retry: false,
    staleTime: 60_000,
  });

  return (
    <Suspense fallback={<LoadingStudio />}>
      <Routes>
        <Route
          path="/login"
          element={
            isLoading ? (
              <LoadingStudio />
            ) : user ? (
              <Navigate to="/" replace />
            ) : (
              <LoginPage />
            )
          }
        />
        <Route
          path="/"
          element={
            <AuthGuard user={user} isLoading={isLoading} render={(u) => <HomePage user={u} />} />
          }
        />
        <Route
          path="/setup"
          element={
            <AuthGuard user={user} isLoading={isLoading} render={(u) => <SetupPage user={u} />} />
          }
        />
        <Route
          path="/session/:id"
          element={
            <AuthGuard
              user={user}
              isLoading={isLoading}
              render={(u) => <InterviewRoomPage user={u} />}
            />
          }
        />
        <Route
          path="/session/:id/report"
          element={
            <AuthGuard user={user} isLoading={isLoading} render={(u) => <ReportPage user={u} />} />
          }
        />
        <Route
          path="/history"
          element={
            <AuthGuard
              user={user}
              isLoading={isLoading}
              render={(u) => <HistoryPage user={u} />}
            />
          }
        />
        <Route
          path="/trends"
          element={
            <AuthGuard user={user} isLoading={isLoading} render={(u) => <TrendsPage user={u} />} />
          }
        />
        <Route
          path="/stories"
          element={
            <AuthGuard
              user={user}
              isLoading={isLoading}
              render={(u) => <StoryBankPage user={u} />}
            />
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}

export default App;
