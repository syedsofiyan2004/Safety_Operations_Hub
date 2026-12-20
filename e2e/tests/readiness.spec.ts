import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test("Operations distinguishes loading, failure, retry and measured counts", async ({ page }) => {
  await login(page, "sup.lena");
  await page.setViewportSize({ width: 1024, height: 576 });
  let releaseOverview!: () => void;
  const overviewGate = new Promise<void>(resolve => { releaseOverview = resolve; });
  let failOverview = true;
  let failMetrics = true;
  let failAlerts = true;
  await page.route("**/api/ops/overview", async route => {
    await overviewGate;
    if (failOverview) await route.fulfill({ status: 503, json: { detail: "Synthetic overview outage" } });
    else await route.continue();
  });
  await page.route("**/api/ops/metrics", async route => {
    if (failMetrics) await route.fulfill({ status: 503, json: { detail: "Synthetic metrics outage" } });
    else await route.continue();
  });
  await page.route("**/api/alerts?*", async route => {
    if (failAlerts) await route.fulfill({ status: 503, json: { detail: "Synthetic alerts outage" } });
    else await route.continue();
  });
  await page.goto("/");
  const counters = page.getByTestId("counters");
  await expect(counters).toHaveAttribute("aria-busy", "true");
  await expect(counters.locator(".tile-n")).toHaveText(Array(8).fill("—"));
  await expect(page.getByText("Loading reconciliation…")).toBeVisible();
  await expect(page.getByText("No open alerts for you or your role.")).toHaveCount(0);
  const rows = await counters.locator(".tile").evaluateAll(tiles => tiles.map(tile => (tile as HTMLElement).offsetTop));
  expect(new Set(rows).size).toBe(2);
  releaseOverview();
  await expect(page.getByText("Overview unavailable")).toBeVisible();
  await expect(counters.locator(".tile-n")).toHaveText(Array(8).fill("—"));
  await expect(page.getByText("Synthetic metrics outage")).toBeVisible();
  await expect(page.getByText("Synthetic alerts outage")).toBeVisible();
  await expect(page.getByTestId("metrics")).toHaveCount(0);

  failOverview = false;
  failMetrics = false;
  failAlerts = false;
  await page.getByRole("button", { name: "Retry", exact: true }).first().click();
  await expect(counters).toHaveAttribute("aria-busy", "false");
  await expect(counters.locator(".tile-n").first()).toHaveText(/^\d+$/);
  await expect(page.getByText(/As of/)).toBeVisible();
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.getByTestId("metrics")).toBeVisible();
  await expect(page.getByText("Synthetic alerts outage")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Intake reconciliation (no silent loss)" })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();

  // A failed periodic/manual refresh must not keep a stale all-clear.
  failOverview = true;
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.getByText("Overview unavailable")).toBeVisible();
  await expect(counters.locator(".tile-n")).toHaveText(Array(8).fill("—"));
});

test("Intake explains why upload is unavailable and displays adapter guidance", async ({ page }) => {
  await login(page, "proc.anna");
  await page.goto("/intake");
  await expect(page.getByRole("button", { name: "Import batch" })).toBeDisabled();
  await expect(page.getByText("Choose a source file to enable import.")).toBeVisible();
  await page.getByTestId("adapter-select").selectOption("email_eml");
  await expect(page.getByText("Expected format: .eml")).toBeVisible();
  await page.getByTestId("upload-file").setInputFiles({ name: "empty.eml", mimeType: "message/rfc822", buffer: Buffer.alloc(0) });
  await expect(page.getByText("Choose a non-empty source file.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Import batch" })).toBeDisabled();
});

test("personal alert navigation and duplicate pages preserve context", async ({ page }) => {
  await login(page, "sup.lena");
  await page.goto("/governance");
  const alert = page.getByTestId("alert-summary");
  await expect(alert).toBeVisible();
  // Rehearsal contains open synthetic alerts from the workflow tests.
  await expect(alert).toHaveAttribute("href", "/?alerts=mine#operations-alerts");
  await alert.click();
  await expect(page).toHaveURL(/alerts=mine#operations-alerts/);
  await expect(page.getByTestId("alert-views").getByRole("button", { name: "For me" })).toHaveClass("active");
  await expect(page.locator("#operations-alerts")).toBeInViewport();
  await page.goto("/duplicates");
  await expect(page.locator(".dup").first()).toBeVisible();
  const count = await page.locator(".dup").count();
  expect(count).toBeLessThanOrEqual(8);
  const pager = page.getByTestId("duplicate-pager");
  if (await pager.isVisible()) {
    const first = await page.locator(".dup").first().getAttribute("data-testid");
    await pager.getByRole("button", { name: "Next" }).click();
    await expect(page.locator(".dup").first()).not.toHaveAttribute("data-testid", first!);
  }
  await page.getByLabel("Search duplicate references").fill("no-such-synthetic-reference");
  await expect(page.getByText("No candidates in this view.")).toBeVisible();
});

test("all six adapter examples can be downloaded", async ({ page }) => {
  await login(page, "proc.anna");
  await page.goto("/intake");
  await page.getByText("Format example and required source metadata").click();
  for (const [adapter, extension] of [
    ["envelope_jsonl", ".jsonl"], ["email_eml", ".eml"], ["call_transcript_txt", ".txt"],
    ["crm_csv", ".csv"], ["social_vendor_json", ".json"], ["sales_form_csv", ".csv"],
  ]) {
    await page.getByTestId("adapter-select").selectOption(adapter);
    const download = page.waitForEvent("download");
    await page.getByTestId("adapter-example").click();
    expect((await download).suggestedFilename()).toBe(`synthetic-example${extension}`);
  }
});
