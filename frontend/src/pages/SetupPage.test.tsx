// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { authApi, presetsApi, resumesApi } from "../lib/api";
import type { PresetsResponse, ResumeItem, User } from "../lib/types";
import { SetupPage } from "./SetupPage";

const TEST_USER: User = {
  id: "user-setup-1",
  email: "setup@studio.local",
  display_name: "Setup Tester",
};

const SAMPLE_PRESETS: PresetsResponse = {
  presets: [],
  personas: [
    {
      id: "friendly_peer",
      label: "Peer",
      description: "Warm collaborative peer.",
    },
  ],
  company_styles: [{ id: "none", label: "Standard", description: "General engineering loop." }],
  round_types: [
    {
      id: "technical",
      label: "Technical",
      conciseness_window_sec: 120,
      rubric_pillars: ["Technical Accuracy"],
    },
  ],
  length_presets: [
    { id: "standard_30m", label: "Standard (30m)", question_count: 5, default_warmup: true },
  ],
  candidate_levels: ["mid", "senior"],
  target_levels: ["mid", "senior"],
};

function makeResume(overrides: Partial<ResumeItem> = {}): ResumeItem {
  return {
    id: "res-1",
    filename: "old_resume.pdf",
    detected_level: "mid",
    parsed_json: {
      skills: ["TypeScript", "PostgreSQL"],
      projects: ["Built telemetry pipeline"],
      years_exp: 4,
      summary: "Backend engineer focused on APIs.",
    },
    created_at: "2026-12-19T00:00:00Z",
    ...overrides,
  };
}

function renderSetup(qc?: QueryClient, user: User = TEST_USER) {
  const queryClient =
    qc ??
    new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/setup"]}>
          <Routes>
            <Route path="/setup" element={<SetupPage user={user} />} />
            <Route path="/login" element={<div data-testid="login-page">Login</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

describe("SetupPage resume lifecycle", () => {
  beforeEach(() => {
    vi.spyOn(presetsApi, "list").mockResolvedValue(SAMPLE_PRESETS);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("does not display previously uploaded resumes after reload or sign-out/sign-in", async () => {
    const oldResume = makeResume({ id: "res-old", filename: "stale_resume.pdf" });
    const listSpy = vi.spyOn(resumesApi, "list").mockResolvedValue([oldResume]);
    vi.spyOn(authApi, "logout").mockResolvedValue({ status: "logged_out" });

    const { queryClient } = renderSetup();
    await waitFor(() => expect(presetsApi.list).toHaveBeenCalled());

    expect(listSpy).not.toHaveBeenCalled();
    expect(screen.queryByText("stale_resume.pdf")).toBeNull();

    queryClient.setQueryData(["resumes"], [oldResume]);

    fireEvent.click(screen.getByRole("button", { name: /^Sign out$/i }));
    await screen.findByTestId("login-page");
    expect(queryClient.getQueryData(["resumes"])).toBeUndefined();
  });

  it("replaces and cleans up previous draft resume when uploading another resume or clicking Remove", async () => {
    const first = makeResume({
      id: "res-first",
      filename: "old_resume.pdf",
      detected_level: "mid",
    });
    const second = makeResume({
      id: "res-second",
      filename: "new_resume.pdf",
      detected_level: "senior",
      parsed_json: {
        skills: ["Go", "Kubernetes"],
        projects: ["Scaled scheduler"],
        years_exp: 7,
        summary: "Senior distributed systems engineer.",
      },
    });

    const uploadSpy = vi
      .spyOn(resumesApi, "upload")
      .mockResolvedValueOnce(first)
      .mockResolvedValueOnce(second);
    const removeSpy = vi.spyOn(resumesApi, "remove").mockResolvedValue(undefined);

    const { container } = renderSetup();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).toBeTruthy();

    fireEvent.change(fileInput, {
      target: { files: [new File(["first"], "old_resume.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByText("old_resume.pdf")).toBeTruthy();

    fireEvent.change(fileInput, {
      target: { files: [new File(["second"], "new_resume.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByText("new_resume.pdf")).toBeTruthy();
    expect(screen.queryByText("old_resume.pdf")).toBeNull();
    expect(uploadSpy).toHaveBeenCalledTimes(2);
    expect(removeSpy).toHaveBeenCalledWith("res-first");

    fireEvent.click(screen.getByRole("button", { name: /^Delete new_resume\.pdf$/i }));
    await waitFor(() => expect(screen.queryByText("new_resume.pdf")).toBeNull());
    expect(removeSpy).toHaveBeenCalledWith("res-second");
  });

  it("clears the empty-context validation alert when context is entered", async () => {
    renderSetup();
    await waitFor(() => expect(presetsApi.list).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /^Start Interview$/i }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Provide at least one context source");

    const topicInput = screen.getByLabelText(/Focus Topic \/ Target Role/i);
    fireEvent.change(topicInput, { target: { value: "Backend Engineer" } });
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});
