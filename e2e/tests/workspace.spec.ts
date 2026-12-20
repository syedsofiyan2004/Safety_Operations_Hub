import { expect, test } from "@playwright/test";
import { capture, login } from "./helpers";

test("workspace priorities, governed provider form and narrow navigation", async ({ page }) => {
  await login(page, "sup.lena");
  await expect(page.getByTestId("mode-banner")).toContainText("Deterministic rules");
  await page.getByRole("button", { name: "Review deadline risks" }).click();
  await expect(page.getByLabel("Risk", { exact: true })).toHaveValue("overdue,due_24h,unknown");
  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: "Audit & governance" }).click();
  await page.getByRole("button", { name: "Configuration control", exact: true }).click();
  const extraction = page.locator("section.card").filter({ has: page.getByRole("heading", { name: /^extraction /i }) });
  await extraction.getByRole("button", { name: "Propose change" }).click();
  await page.getByTestId("config-provider").selectOption("ollama");
  await page.getByTestId("config-model").fill("qwen2.5:1.5b");
  const content = await extraction.locator("textarea.code").inputValue();
  expect(JSON.parse(content).external_provider).toBe("ollama");
  expect(JSON.parse(content).external_model).toBe("qwen2.5:1.5b");
  await capture(page, "08-governed-extraction");
  await page.goto("/duplicates");
  await expect(page.locator("h1")).toContainText("Duplicate candidates");
  await expect(page.locator(".dup").first()).toBeVisible();
  await capture(page, "09-duplicate-review");
  await page.setViewportSize({ width: 390, height: 844 });
  for (const route of ["/", "/intake", "/cases", "/duplicates", "/gateway", "/governance"]) {
    await page.goto(route);
    await expect(page.locator("h1")).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
  }
  await expect(page.getByTestId("audit-table")).toBeVisible();
  await capture(page, "10-mobile-workspace");
  await page.screenshot({ path: "test-results/workspace-mobile.png", fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  await expect(page.getByTestId("work-queue")).toBeVisible();
  await page.screenshot({ path: "test-results/workspace-desktop.png", fullPage: true });
});

test("governance rejects non-object JSON without crashing", async ({ page }) => {
  await login(page, "sup.lena");
  await page.goto("/governance");
  await page.getByRole("button", { name: "Configuration control", exact: true }).click();
  const extraction = page.locator("section.card").filter({ has: page.getByRole("heading", { name: /^extraction /i }) });
  await extraction.getByRole("button", { name: "Propose change" }).click();
  const editor = extraction.locator("textarea.code");
  const original = await editor.inputValue();
  for (const invalid of ["null", "[]", "1", '"text"', "{broken"]) {
    await editor.fill(invalid);
    await expect(extraction.getByRole("button", { name: "Propose revision" })).toBeDisabled();
    await expect(page.getByTestId("config-provider")).toBeDisabled();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  }
  await editor.fill(original);
  await expect(page.getByTestId("config-provider")).toBeEnabled();
});
