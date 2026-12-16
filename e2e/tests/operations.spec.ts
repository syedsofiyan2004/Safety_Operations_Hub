import { expect, test } from "@playwright/test";
import { capture, login, logout, pw, uploadJsonl } from "./helpers";

const run = Date.now().toString(36).toUpperCase();
const received = new Date(Date.now() - 2 * 3600_000).toISOString();
const good = `OPS-${run}-1`;
const broken = `OPS-${run}-2`;
const rows = [
  JSON.stringify({
    source_id: good, channel: "email", language: "en", company_received_at: received, synthetic: true,
    receipt_evidence: { kind: "synthetic_source_metadata", reference: `${good}-receipt` },
    narrative: "Reporter R-SYN-701 says patient P-SYN-701 developed nausea after Biologic-Y.",
  }),
  JSON.stringify({
    source_id: broken, channel: "email", language: 5, company_received_at: received, synthetic: true,
    narrative: "Reporter R-SYN-702 says patient P-SYN-702 developed a rash after Biologic-Y.",
  }),
];

test("background import, quarantine recovery, claim and supervisor reassignment", async ({ page }) => {
  // 1. Upload is queued; the worker imports it; the malformed row is quarantined, not lost.
  await login(page, "proc.anna");
  const batchRow = await uploadJsonl(page, `ops-${run}.jsonl`, rows);
  await expect(batchRow).toContainText("1"); // one quarantined row

  // 2. Processor recovers the quarantined row with a corrected record and a signature.
  await page.getByTestId("quarantine-search").fill(broken);
  const q = page.getByTestId("quarantine-list").locator("li", { hasText: broken });
  await expect(q).toContainText("invalid field type");
  await q.getByRole("button", { name: "Recover…" }).click();
  const fixed = {
    source_id: broken, channel: "email", language: "en", company_received_at: received, synthetic: true,
    narrative: "Reporter R-SYN-702 says patient P-SYN-702 developed a rash after Biologic-Y.",
  };
  await q.getByTestId("recover-record").fill(JSON.stringify(fixed, null, 2));
  await q.getByTestId("recover-evidence").fill(`Vendor ticket ${run}`);
  await q.getByTestId("recover-reason").fill("Vendor confirmed the language code should be English.");
  await q.getByTestId("sig-quarantine_recovery").fill(pw("proc.anna"));
  await q.getByRole("button", { name: "Sign recovery" }).click();
  await expect(page.getByTestId("quarantine-list").locator("li", { hasText: broken })).toHaveCount(0);
  await page.getByLabel("open only").uncheck();
  const done = page.getByTestId("quarantine-list").locator("li", { hasText: broken });
  await expect(done).toContainText("reprocessed");
  await expect(done.getByRole("link", { name: /IN-/ })).toBeVisible();
  await capture(page, "06-quarantine-recovered");

  // 3. Recovered item is searchable in intake and on the work queue; processor claims it.
  await page.goto("/");
  await page.getByTestId("queue-search").fill(broken);
  const queueRow = page.getByTestId("work-queue").locator("tr", { hasText: broken });
  await expect(queueRow).toBeVisible();
  await queueRow.getByRole("button", { name: "Claim" }).click();
  await expect(queueRow).toContainText("Anna");
  await page.getByTestId("queue-owner").selectOption("me");
  await expect(page.getByTestId("work-queue").locator("tr", { hasText: broken })).toBeVisible();
  await expect(page.getByTestId("alert-summary")).toBeVisible();
  await logout(page);

  // 4. Supervisor reassigns someone else's work, with a reason.
  await login(page, "sup.lena");
  await page.getByTestId("queue-search").fill(broken);
  const supRow = page.getByTestId("work-queue").locator("tr", { hasText: broken });
  await supRow.getByRole("button", { name: "Assign…" }).click();
  await supRow.getByTestId("assign-select").selectOption({ label: "Ben Moreau (processor)" });
  await supRow.getByTestId("assign-reason").fill("Rebalancing workload for today");
  await supRow.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("work-queue").locator("tr", { hasText: broken })).toContainText("Ben Moreau");
  await capture(page, "07-operations-assignment");
});
