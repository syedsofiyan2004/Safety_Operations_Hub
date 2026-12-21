import { expect, test } from "@playwright/test";
import { login, logout, pw } from "./helpers";

test("admin-only user directory and account lifecycle", async ({ page }) => {
  await login(page, "admin.omar");
  await page.goto("/governance");
  await page.getByRole("button", { name: "Users", exact: true }).click();
  await expect(page.getByTestId("users-table")).toBeVisible();
  const username = `uat.user.${Date.now().toString(36)}@pharmacovigilance.com`;
  const password = `Synthetic-Test-${Date.now()}!`;
  await page.getByRole("button", { name: "Add user" }).click();
  const form = page.getByTestId("account-form");
  await form.getByLabel("Username (email format)", { exact: true }).fill(username);
  await form.getByLabel("Display name").fill("Synthetic User Management Test");
  await form.getByTestId("account-role").selectOption("processor");
  await form.getByLabel("New password").fill(password);
  await form.getByLabel("Reason", { exact: true }).fill("Automated synthetic rehearsal account provisioning");
  await form.getByLabel("Administrator password").fill(pw("admin.omar"));
  await form.getByRole("button", { name: "Create user" }).click();
  await expect(page.getByText("User created.")).toBeVisible();
  await page.getByLabel("Search users").fill(username);
  const row = page.getByTestId(`user-${username}`);
  await expect(row).toContainText("processor");
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await form.getByTestId("account-role").selectOption("medical_reviewer");
  await form.getByLabel("Reason", { exact: true }).fill("Automated synthetic rehearsal role transition");
  await form.getByLabel("Administrator password").fill(pw("admin.omar"));
  await form.getByRole("button", { name: "Save account" }).click();
  await expect(row).toContainText("medical reviewer");
  await logout(page);

  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("current-user")).toContainText("medical reviewer");
  await page.goto("/governance");
  await expect(page.getByRole("button", { name: "Users", exact: true })).toHaveCount(0);
  expect((await page.request.get("/api/users")).status()).toBe(403);
  await logout(page);

  await login(page, "admin.omar");
  await page.goto("/governance");
  await page.getByRole("button", { name: "Users", exact: true }).click();
  await page.getByLabel("Search users").fill(username);
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await form.getByLabel("Active account").uncheck();
  await form.getByLabel("Reason", { exact: true }).fill("Deactivate automated rehearsal test account");
  await form.getByLabel("Administrator password").fill(pw("admin.omar"));
  await form.getByRole("button", { name: "Save account" }).click();
  await expect(row).toContainText("inactive");
  await page.getByRole("button", { name: "Audit trail" }).click();
  await page.getByTestId("verify-chain").click();
  await expect(page.getByTestId("chain-result")).toContainText("Chain intact");
});

for (const username of ["proc.anna", "med.rhea", "sup.lena", "audit.ida"]) {
  test(`user directory hidden from ${username}`, async ({ page }) => {
    await login(page, username);
    await page.goto("/governance");
    await expect(page.getByRole("button", { name: "Users", exact: true })).toHaveCount(0);
    expect((await page.request.get("/api/users")).status()).toBe(403);
  });
}
