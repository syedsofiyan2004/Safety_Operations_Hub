import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// Passwords are generated at bootstrap into the git-ignored .local folder; never hard-code them.
const credsPath = process.env.SOH_DEMO_CREDENTIALS ?? resolve(import.meta.dirname, "..", "..", ".local", "demo-credentials.txt");
const creds = new Map(
  readFileSync(credsPath, "utf-8")
    .split(/\r?\n/)
    .filter((l) => l && !l.startsWith("#"))
    .map((l) => {
      const [user, , pw] = l.split("\t");
      return [user, pw] as const;
    }),
);
const pw = (user: string) => {
  const v = creds.get(user);
  if (!v) throw new Error(`no demo credential for ${user}`);
  return v;
};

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

const shotsDir = resolve(import.meta.dirname, "..", "..", "docs", "screenshots");
async function capture(page: Page, name: string) {
  if (process.env.SOH_CAPTURE === "1") await page.screenshot({ path: resolve(shotsDir, `${name}.png`), fullPage: true });
}

async function login(page: Page, user: string) {
  await page.goto("/");
  await page.getByLabel("Username").fill(user);
  await page.getByLabel("Password").fill(pw(user));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("current-user")).toBeVisible();
  await expect(page.getByTestId("mode-banner")).toContainText("SYNTHETIC DATA ONLY");
}

async function logout(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
}

async function openItem(page: Page, sourceId: string) {
  await page.goto("/intake");
  await page.getByRole("button", { name: "All items" }).click();
  const row = page.getByTestId("items-table").locator("tr", { hasText: sourceId });
  await row.getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("IN-");
}

async function waitForTriage(page: Page) {
  for (let i = 0; i < 30; i++) {
    if (await page.getByTestId("disposition-form").isVisible()) return;
    await page.waitForTimeout(2000);
    await page.getByRole("button", { name: "Refresh" }).click();
  }
  throw new Error("item never reached triage (worker extraction)");
}

test("intake to simulated SafetyOne ACK, with signatures, RBAC and audit", async ({ page }) => {
  // 1. Processor imports a batch; every received row is reconciled.
  await login(page, "proc.anna");
  await page.goto("/intake");
  await page.getByTestId("adapter-select").selectOption("envelope_jsonl");
  await page.getByTestId("upload-file").setInputFiles({
    name: `e2e-${run}.jsonl`,
    mimeType: "application/json",
    buffer: Buffer.from(batch.map((r) => JSON.stringify(r)).join("\n") + "\n"),
  });
  await page.getByRole("button", { name: "Import batch" }).click();
  const batchRow = page.getByTestId("batches-table").locator("tr", { hasText: `e2e-${run}.jsonl` });
  await expect(batchRow).toContainText("reconciled");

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
  await page.goto("/gateway");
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

  // 8. Audit chain verifies intact.
  await page.goto("/governance");
  await page.getByTestId("verify-chain").click();
  await expect(page.getByTestId("chain-result")).toContainText("Chain intact");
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
