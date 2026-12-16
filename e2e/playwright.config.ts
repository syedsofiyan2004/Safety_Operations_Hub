import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 180_000,
  expect: { timeout: 20_000 },
  workers: 1,
  reporter: [["list"]],
  outputDir: "./test-results",
  use: {
    baseURL: process.env.SOH_BASE_URL ?? "http://127.0.0.1:8080",
    channel: process.env.SOH_BROWSER_CHANNEL ?? "msedge",
    headless: true,
    screenshot: "only-on-failure",
    trace: "off",
  },
});
