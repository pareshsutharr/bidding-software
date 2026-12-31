import { defineConfig, devices } from "@playwright/test";

// Runs against an app that is already running with demo data.
// Uses the installed Google Chrome; set E2E_CHANNEL= (empty) to use Playwright's own browser.
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  workers: 1,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    launchOptions: { args: ["--host-resolver-rules=MAP *.gem.gov.in ~NOTFOUND"] }, // no test ever reaches GeM
    channel: (process.env.E2E_CHANNEL ?? "chrome") || undefined,
    baseURL: process.env.E2E_URL ?? "http://127.0.0.1:3000",
    timezoneId: "America/New_York", // the app must show IST whatever the computer's zone
    actionTimeout: 10_000,
    screenshot: "only-on-failure",
  },
});
