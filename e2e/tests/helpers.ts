import { expect, type Page } from "@playwright/test";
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

const loginName = (user: string) => creds.has(user) ? user :
  `${user === "admin.omar" ? "admin.lukas" : user}@pharmacovigilance.com`;

export const pw = (user: string) => {
  const v = creds.get(loginName(user));
  if (!v) throw new Error(`no demo credential for ${user}`);
  return v;
};

const shotsDir = resolve(import.meta.dirname, "..", "..", "docs", "screenshots");
export async function capture(page: Page, name: string) {
  if (process.env.SOH_CAPTURE === "1") await page.screenshot({ path: resolve(shotsDir, `${name}.png`), fullPage: true });
}

export async function login(page: Page, user: string) {
  await page.goto("/");
  await page.getByLabel("Username").fill(loginName(user));
  await page.getByLabel("Password").fill(pw(user));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("current-user")).toBeVisible();
  await expect(page.getByTestId("mode-banner")).toContainText("SYNTHETIC DATA ONLY");
}

export async function logout(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
}

export async function uploadJsonl(page: Page, filename: string, rows: string[]) {
  await page.goto("/intake");
  await page.getByTestId("adapter-select").selectOption("envelope_jsonl");
  await page.getByTestId("upload-file").setInputFiles({
    name: filename,
    mimeType: "application/json",
    buffer: Buffer.from(rows.join("\n") + "\n"),
  });
  await page.getByRole("button", { name: "Import batch" }).click();
  await expect(page.getByText("queued:")).toBeVisible();
  const batchRow = page.getByTestId("batches-table").locator("tr", { hasText: filename });
  await expect(batchRow).toContainText("reconciled", { timeout: 30_000 });
  return batchRow;
}

export async function openItem(page: Page, sourceId: string) {
  await page.goto("/intake");
  await page.getByRole("button", { name: "All items" }).click();
  await page.getByTestId("items-search").fill(sourceId);
  const row = page.getByTestId("items-table").locator("tr", { hasText: sourceId });
  await row.getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("IN-");
}
