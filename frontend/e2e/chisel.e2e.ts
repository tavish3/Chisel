import { expect, test } from "@playwright/test";

const SEEDED_VOICE_POLISH_ID = "d1f6cd89-137e-5415-9a8d-9f845627e845";

test.describe("Chisel End-to-End Verification", () => {
  test("Demo Login -> Text 10m Sprint -> Answer Q1 -> Early Exit -> 4-Part Report -> Archive Drill-Down & Delete", async ({
    page,
  }) => {
    const externalFontRequests: string[] = [];
    page.on("request", (req) => {
      const url = req.url();
      if (
        (url.includes("fonts.googleapis.com") || url.includes("fonts.gstatic.com")) &&
        !url.startsWith("http://localhost:5173")
      ) {
        externalFontRequests.push(url);
      }
    });

    // 1. Open app -> redirected to /login -> verify Chisel branding
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);
    const brandImg = page.locator('img[alt="Chisel"]');
    await expect(brandImg).toBeVisible();
    await expect(page.getByText("Chisel", { exact: true }).first()).toBeVisible();

    // 2. Sign in with demo account credentials -> lands on Home
    await page.getByLabel(/^Email$/i).fill("demo@chisel.com");
    await page.getByLabel(/^Password$/i).fill("demo1234");
    await page.getByRole("button", { name: /^Sign In$/i }).last().click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("nav-user-name")).toHaveText("Demo Studio");
    expect(externalFontRequests).toEqual([]);

    // 3. Configure Text Mode 10-min Sprint on /setup
    await page.getByRole("link", { name: /Custom calibration/i }).click();
    await expect(page).toHaveURL(/\/setup$/);

    await page.getByRole("button", { name: /Text Mode/i }).click();
    await expect(page.getByText("Voice Timing Controls")).toHaveCount(0);

    await page.getByRole("button", { name: /10m Sprint/i }).click();
    const uniqueTopic = `E2E Distributed Redis Caching ${Date.now()}`;
    await page.getByLabel(/Focus Topic \/ Target Role/i).fill(uniqueTopic);

    await page.getByRole("button", { name: /Start Interview/i }).click();
    await expect(page).toHaveURL(/\/session\/[0-9a-f-]+$/);

    const sessionMatch = page.url().match(/\/session\/([0-9a-f-]+)$/);
    expect(sessionMatch).not.toBeNull();
    const sessionId = sessionMatch![1];

    // 4. Wait for live Gemini plan_session Q1 prompt to load
    const composer = page.getByPlaceholder(/Type your response/i);
    await expect(composer).toBeVisible({ timeout: 60_000 });
    await expect(composer).toBeEnabled({ timeout: 60_000 });
    await expect(page.getByText(/Question 1 of 3/i)).toBeVisible();

    // 5. Answer Q1 cleanly and wait for interviewer response turn
    await composer.fill(
      "In our payments API, we deployed Redis Cluster with singleflight request coalescing, " +
        "a 5-second stale-while-revalidate window, and 15% randomized TTL jitter. That cut " +
        "PostgreSQL primary read QPS by 72% and lowered p99 checkout latency from 410ms to 85ms.",
    );
    await page.getByRole("button", { name: /Send Answer/i }).click();

    await expect(page.getByText(/Interviewer is reviewing your response/i)).toBeHidden({
      timeout: 60_000,
    });
    await expect(composer).toBeEnabled({ timeout: 60_000 });

    // 6. Early Exit -> transitions to /session/:id/report and completes live Gemini grading
    await page.getByRole("button", { name: /^End Early$/i }).click();
    await page.getByRole("button", { name: /^Confirm End Early$/i }).click();
    await expect(page).toHaveURL(new RegExp(`/session/${sessionId}/report$`), {
      timeout: 30_000,
    });

    const gradeHeader = page.getByTestId("report-grade-header");
    await expect(gradeHeader).toBeVisible({ timeout: 180_000 });
    await expect(page.getByText("Rubric Breakdown")).toBeVisible();

    // 7. Verify 4-part Evidence Card on Transcript & Critique tab
    await page.getByRole("tab", { name: /Transcript & Critique/i }).click();
    const critiqueCard = page.getByTestId("question-critique-0");
    await expect(critiqueCard).toBeVisible();
    await expect(critiqueCard.getByText("Evidence Quote")).toBeVisible();
    await expect(critiqueCard.getByText("What's Good")).toBeVisible();
    await expect(critiqueCard.getByText("What's Missing")).toBeVisible();
    await expect(critiqueCard.getByText("How to Improve")).toBeVisible();

    const rewriteBtn = critiqueCard.getByRole("button", { name: /Rewrite in Your Words/i });
    await expect(rewriteBtn).toBeVisible();
    await rewriteBtn.click();
    await expect(critiqueCard.getByText("Your Experience, Tightened")).toBeVisible();

    // 8. Archive drill-down -> open report from /history -> return & delete session
    await page.getByRole("link", { name: /^History$/i }).click();
    await expect(page).toHaveURL(/\/history$/);

    const historyRow = page.getByTestId(`history-row-${sessionId}`);
    await expect(historyRow).toBeVisible();

    await historyRow.getByRole("link", { name: /View Report/i }).click();
    await expect(page).toHaveURL(new RegExp(`/session/${sessionId}/report$`));
    await expect(page.getByTestId("report-grade-header")).toBeVisible();

    await page.getByRole("link", { name: /^History$/i }).click();
    await expect(page).toHaveURL(/\/history$/);

    const rowToDelete = page.getByTestId(`history-row-${sessionId}`);
    await expect(rowToDelete).toBeVisible();
    await rowToDelete.getByRole("button", { name: /^Delete$/i }).click();
    await rowToDelete.getByRole("button", { name: /^Confirm$/i }).click();
    await expect(rowToDelete).toHaveCount(0);
  });

  test("Seeded Demo Studio audio seeks cleanly in wavesurfer.js and Trends/Story Bank load", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel(/^Email$/i).fill("demo@chisel.com");
    await page.getByLabel(/^Password$/i).fill("demo1234");
    await page.getByRole("button", { name: /^Sign In$/i }).last().click();
    await expect(page).toHaveURL(/\/$/);

    // Open seeded Voice Polish Retake report
    await page.goto(`/session/${SEEDED_VOICE_POLISH_ID}/report`);
    await expect(page.getByTestId("report-grade-header")).toBeVisible();
    await expect(page.getByTestId("retake-delta-pill")).toContainText("+16 pts vs Parent");
    await expect(page.getByTestId("retake-comparison-card")).toBeVisible();

    // Check Voice Delivery tab
    await page.getByRole("tab", { name: /Voice Delivery/i }).click();
    const deliveryTab = page.getByTestId("voice-delivery-tab");
    await expect(deliveryTab).toBeVisible();
    await expect(deliveryTab).toContainText("139 WPM");
    await expect(deliveryTab).toContainText("OPTIMAL PACE");

    // Check SyncedWaveformPlayer loads Turn 1 (warmup) and seeks cleanly on Turn 5 segment click
    await page.getByRole("tab", { name: /Transcript & Critique/i }).click();
    const player = page.getByTestId("synced-waveform-player");
    await expect(player).toBeVisible();
    await expect(player).not.toContainText("Could not load turn audio.");
    await expect(player).toContainText(/\/ 0:0[45]/);

    const turn5Segment = page.getByRole("button", {
      name: /reducing Postgres primary read QPS by 74 percent/i,
    });
    await turn5Segment.click();

    await expect(player).not.toContainText("Could not load turn audio.");
    await expect(player).toContainText(/0:0[5-9]\s*\/\s*0:1[34]/);

    // Check Trends & Readiness and Story Bank pages render seeded data cleanly
    await page.getByRole("link", { name: /^Trends$/i }).click();
    await expect(page).toHaveURL(/\/trends$/);
    await expect(page.getByTestId("readiness-card")).toBeVisible();
    await expect(page.getByTestId("study-checklist-card")).toBeVisible();

    await page.getByRole("link", { name: /^Story Bank$/i }).click();
    await expect(page).toHaveURL(/\/stories$/);
    await expect(page.getByText("Zero-Downtime Checkout Schema Migration")).toBeVisible();
  });
});
