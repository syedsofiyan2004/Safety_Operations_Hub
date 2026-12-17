import { expect, test } from "@playwright/test";
import { login, uploadJsonl } from "./helpers";

test("server-selected timing task, mode visibility, abandonment and live metrics", async ({ page }) => {
  await login(page, "proc.ben");
  // Supply eligible work even on a newly bootstrapped stack.
  const source = `TIMING-${Date.now().toString(36)}`;
  await uploadJsonl(page, `${source}.jsonl`, [JSON.stringify({
    source_id: source, channel: "email", language: "en", synthetic: true,
    company_received_at: new Date(Date.now() - 3600_000).toISOString(),
    receipt_evidence: { kind: "synthetic_source_metadata", reference: source },
    narrative: "Reporter R-SYN-711 says patient P-SYN-711 had a rash after Biologic-X.",
  })]);
  await expect.poll(async () => {
    const items = await (await page.request.get(`/api/intake/items?q=${source}`)).json();
    return items[0]?.latest_extraction_id;
  }, { timeout: 30_000 }).toBeTruthy();
  await page.goto("/");
  await expect(page.getByTestId("metrics")).toContainText("Company receipt");
  await expect(page.getByTestId("effort-kpi")).toContainText("insufficient sample");
  await page.getByTestId("timing-next").click();
  await expect(page).toHaveURL(/\/intake\/items\/\d+$/);
  await expect(page.getByText("Timed task running in")).toBeVisible();
  const response = await page.request.get("/api/intake/timing/current");
  expect(response.ok()).toBeTruthy();
  const timing = await response.json();
  expect(["manual", "assisted"]).toContain(timing.mode);
  if (timing.mode === "manual") {
    await expect(page.getByText("Suggestions and the screening category are hidden", { exact: false })).toBeVisible();
    await expect(page.getByTestId("suggestions")).not.toBeVisible();
    await expect(page.getByTestId("crit-patient")).toHaveValue("uncertain");
  } else {
    await expect(page.getByTestId("suggestions")).toContainText("Local rules (no AI)");
  }
  await page.getByPlaceholder("Reason for abandoning").fill("Automated browser verification; exclude from human timing study");
  await page.getByRole("button", { name: "Abandon timed task" }).click();
  await expect(page.getByText("Timed task running in")).not.toBeVisible();
  expect(await (await page.request.get("/api/intake/timing/current")).json()).toBeNull();
  await page.goto("/");
  await expect(page.getByTestId("effort-kpi")).toContainText("insufficient sample");
});
