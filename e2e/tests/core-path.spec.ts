import { expect, test, type Page } from "@playwright/test";
import { capture, login, logout, openItem, pw, uploadJsonl } from "./helpers";

const run = Date.now().toString(36).toUpperCase();
const patientNo = String(800 + Math.floor(Math.random() * 199));
const reporterNo = String(800 + Math.floor(Math.random() * 199));
const received = new Date(Date.now() - 3 * 3600_000).toISOString();

const batch = [
  {
    source_id: `E2E-${run}-1`,
    channel: "email",
    language: "de",
    company_received_at: received,
    safety_received_at: new Date(Date.now() - 3600_000).toISOString(),
    receipt_evidence: { kind: "synthetic_source_metadata", reference: `E2E-${run}-1-receipt` },
    narrative: `Meldung von R-SYN-${reporterNo}: Patient P-SYN-${patientNo} meldete am 30. November einen Hautausschlag nach Einnahme von Biologic-X.`,
    synthetic: true,
  },
  {
    source_id: `E2E-${run}-2`,
    channel: "call_transcript",
    language: "en",
    receipt_evidence: { kind: "synthetic_source_metadata", reference: `E2E-${run}-2-receipt` },
    narrative: `Reporter R-SYN-${reporterNo} said patient P-SYN-${patientNo} developed a headache after taking Biologic-X.`,
    synthetic: true,
  },
];

async function waitForTriage(page: Page) {
  for (let i = 0; i < 30; i++) {
    if (await page.getByTestId("disposition-form").isVisible()) return;
    await page.waitForTimeout(2000);
    await page.getByRole("button", { name: "Refresh" }).click();
  }
  throw new Error("item never reached triage (worker extraction)");
}

test("intake to simulated SafetyOne ACK, with signatures, RBAC and audit", async ({ page }) => {
  // 1. Processor imports a batch; the background worker reconciles every received row.
  await login(page, "proc.anna");
  await uploadJsonl(page, `e2e-${run}.jsonl`, batch.map((r) => JSON.stringify(r)));

  // 2. Unknown receipt is surfaced for urgent review, never dated.
  await openItem(page, `E2E-${run}-2`);
  await expect(page.getByText("No reporting clock can be dated from this item")).toBeVisible();

  // 3. Processor triages the complete item from evidence-anchored suggestions and creates a case.
  await openItem(page, `E2E-${run}-1`);
  await waitForTriage(page);
  await expect(page.getByTestId("suggestions")).toContainText("Local rules (no AI)");
  for (const c of ["patient", "reporter", "suspect_product", "adverse_event"]) {
    await expect(page.getByTestId(`crit-${c}`)).toHaveValue("present");
  }
  await capture(page, "02-triage-workbench");
  await page.getByTestId("disposition-reason").fill("All four minimum criteria verified against the source text.");
  await expect(page.getByTestId("disposition-submit")).toBeDisabled();
  for (const c of ["patient", "reporter", "suspect_product", "adverse_event"]) {
    await expect(page.getByTestId(`review-${c}`)).not.toBeChecked();
    await page.getByTestId(`review-${c}`).check();
  }
  await expect(page.getByTestId("disposition-submit")).toBeDisabled();
  await page.getByTestId("review-fields").check();
  await expect(page.getByTestId("disposition-submit")).toBeEnabled();
  // Edits invalidate the affected acknowledgement while leaving the assisted values in place.
  const evidence = page.getByTestId("crit-ev-patient");
  const originalQuote = await evidence.inputValue();
  await evidence.fill("not a source quote");
  await expect(page.getByTestId("review-patient")).not.toBeChecked();
  await expect(page.getByTestId("review-patient")).toBeDisabled();
  await expect(page.getByTestId("disposition-submit")).toBeDisabled();
  await evidence.fill(originalQuote);
  await page.getByTestId("review-patient").check();
  await page.getByTestId("disposition-submit").click();
  await expect(page).toHaveURL(/\/cases\/\d+$/);
  const caseUrl = page.url();
  await expect(page.getByTestId("clock-initial")).toContainText("provisional");

  // 4. Processor cannot assess; verification needs re-authentication bound to the revision.
  await expect(page.getByText("Medical assessment opens after processor verification.")).toBeVisible();
  await page.getByTestId("sig-case_verification").fill("wrong-password");
  await page.getByRole("button", { name: "Sign verification" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByTestId("sig-case_verification").fill(pw("proc.anna"));
  await page.getByRole("button", { name: "Sign verification" }).click();
  await expect(page.getByText("The current revision carries a valid verification signature.")).toBeVisible();
  await expect(page.getByText("Only medical reviewers can assess")).toBeVisible();
  await logout(page);

  // 5. Medical reviewer assesses serious + unexpected; the 15-day pilot clock becomes verified.
  await login(page, "med.rhea");
  await page.goto(caseUrl);
  await expect(page.getByTestId("case-next-action")).toContainText("Medical reviewer");
  await expect(page.getByTestId("seriousness")).toHaveValue("");
  await expect(page.getByTestId("expectedness")).toHaveValue("");
  await expect(page.getByTestId("causality")).toHaveValue("");
  await expect(page.getByRole("button", { name: "Sign medical assessment" })).toBeDisabled();
  await page.getByTestId("seriousness").selectOption("serious");
  await page.getByTestId("sc-hospitalisation").check();
  await page.getByTestId("expectedness").selectOption("unexpected");
  await page.getByTestId("causality").selectOption("related");
  await page.getByTestId("rationale").fill("Synthetic case: hospitalisation reported; event not listed in reference information.");
  await page.getByTestId("sig-medical_assessment").fill(pw("med.rhea"));
  await page.getByRole("button", { name: "Sign medical assessment" }).click();
  await expect(page.getByTestId("current-assessment")).toContainText("serious");
  await expect(page.getByTestId("clock-initial")).toContainText("verified");
  await capture(page, "03-case-after-medical-assessment");
  await logout(page);

  // 6. Processor generates the reviewed export; supervisor releases with signature and submits.
  await login(page, "proc.anna");
  await page.goto(caseUrl);
  await page.getByTestId("generate-export").click();
  await expect(page.getByText("Export generated and validated")).toBeVisible();
  await logout(page);

  await login(page, "sup.lena");
  await page.goto(caseUrl);
  const caseRef = (await page.getByRole("heading", { level: 1 }).innerText()).match(/SOH-\d+/)![0];
  await page.getByTestId("case-progress").getByRole("link", { name: "Open gateway" }).click();
  await expect(page).toHaveURL(/gateway\?case=\d+/);
  await expect(page.getByTestId("gateway-case-context")).toContainText(caseRef);
  await expect(page.locator(".export")).toHaveCount(1);
  await expect(page.getByTestId("scoped-simulator-note")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Simulator status" })).toHaveCount(0);
  await expect(page.getByText("E2B(R3) validation")).toBeVisible();
  const exp = page.locator(".export", { hasText: caseRef }).first();
  await exp.getByRole("button", { name: "Release…" }).click();
  await exp.getByTestId("sig-export_release").fill(pw("sup.lena"));
  await exp.getByRole("button", { name: "Sign release" }).click();
  await expect(exp).toContainText("released");
  await exp.getByTestId("submit-import").click();
  for (let i = 0; i < 30; i++) {
    await page.waitForTimeout(2000);
    await page.getByRole("button", { name: "Refresh" }).click();
    if (await page.locator(".export", { hasText: caseRef }).first().getByText("ACK").isVisible()) break;
  }
  await expect(page.locator(".export", { hasText: caseRef }).first()).toContainText("accepted");
  await capture(page, "04-gateway-simulated-ack");

  // 7. Case reaches simulated import acceptance; clock completion is labelled as simulated.
  await page.goto(caseUrl);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("import accepted");
  await expect(page.getByTestId("clock-initial")).toContainText("simulated import ack");
  await expect(page.getByTestId("clock-initial")).toContainText("Historical due time");
  await expect(page.getByTestId("clock-initial")).not.toContainText(/\(in \d|\d+[hd] ago/);
  const exportLink = page.getByRole("link", { name: /^EXP-/ }).first();
  await exportLink.click();
  await expect(page).toHaveURL(/gateway\?case=\d+&export=\d+/);
  await expect(page.locator(".export")).toHaveCount(1);
  await page.getByRole("link", { name: "Return to case" }).click();
  await expect(page).toHaveURL(caseUrl);
  const caseDownload = page.waitForEvent("download");
  await page.getByTestId("case-evidence-pack").click();
  const casePack = await caseDownload;
  expect(casePack.suggestedFilename()).toMatch(/\.zip$/);
  expect(await casePack.failure()).toBeNull();

  // 8. Audit chain verifies intact.
  await page.goto("/governance");
  await page.getByTestId("verify-chain").click();
  await expect(page.getByTestId("chain-result")).toContainText("Chain intact");
  const inspectionDownload = page.waitForEvent("download");
  await page.getByTestId("inspection-pack").click();
  const inspectionPack = await inspectionDownload;
  expect(inspectionPack.suggestedFilename()).toMatch(/\.zip$/);
  expect(await inspectionPack.failure()).toBeNull();
  await capture(page, "05-audit-chain-verified");
  await page.goto("/");
  await expect(page.getByTestId("work-queue")).toBeVisible();
  await capture(page, "01-operations-queue");
});

test("server-side RBAC: auditor cannot act, processor cannot read audit trail", async ({ page }) => {
  await login(page, "audit.ida");
  const res = await page.request.post("/api/alerts/evaluate", {
    headers: { "x-csrf-token": (await page.context().cookies()).find((c) => c.name === "soh_csrf")?.value ?? "" },
  });
  expect(res.status()).toBe(403);
  await logout(page);
  await login(page, "proc.anna");
  const audit = await page.request.get("/api/audit");
  expect(audit.status()).toBe(403);
});
