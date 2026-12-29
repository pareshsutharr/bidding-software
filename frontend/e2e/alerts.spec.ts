import { existsSync, readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

// The api and the worker must send their mail to the fake server, which keeps it in a file (README, "Tests"):
//   python -m tests.fake_smtp 1025 mail.txt      SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_SECURITY=none EMAIL_FROM=…
const file = process.env.E2E_MAIL_FILE;
test.skip(!file, "E2E_MAIL_FILE is not set");
test.use({ actionTimeout: 10_000 });

const PASSWORD = "demo-password-123";
const mails = (to: string) => (existsSync(file!) ? readFileSync(file!, "utf8") : "").split("=====").filter((m) => m.includes(`To: ${to}`));
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

async function logIn(page: Page, email: string) {
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}
async function send(page: Page, method: string, path: string, data?: unknown) {
  const r = await page.request.fetch(`/api${path}`, { method, data, headers: { "X-Requested-With": "gem-bids" } });
  expect(r.ok(), `${method} ${path}: ${await r.text()}`).toBeTruthy();
  return r.status() === 204 ? null : r.json();
}

test("alerts in the app and by email", async ({ page }) => {
  test.setTimeout(180_000);
  const key = String(Date.now()).slice(-8);
  const [boss, staff] = [`boss-${key}@gem-e2e.in`, `staff-${key}@gem-e2e.in`];

  // A demo login can receive no email, and is told so.
  await logIn(page, "admin@example.com");
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Alerts" }).click();
  await expect(page.getByText("Email is set up.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Send me a test email" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "demo address" })).toBeVisible();
  await send(page, "POST", "/users", { name: `Boss ${key}`, email: boss, roles: ["manager", "admin"], password: PASSWORD });
  await send(page, "POST", "/users", { name: `Staff ${key}`, email: staff, roles: ["executive"], password: PASSWORD });

  // A real address gets the test email.
  await logIn(page, boss);
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Alerts" }).click();
  await page.getByRole("button", { name: "Send me a test email" }).click();
  await expect(page.getByText("The mail server took the test email.", { exact: false })).toBeVisible();
  await expect.poll(() => mails(boss).length).toBe(1);

  // The executive turns off one kind of email; the choice stays.
  await logIn(page, staff);
  await page.getByRole("button", { name: `Staff ${key}` }).click();
  await page.getByRole("menuitem", { name: "My alerts" }).click();
  await expect(page.getByRole("heading", { name: "My alerts" })).toBeVisible();
  await expect(page.getByText("Approvals waiting for me")).toHaveCount(0);
  const closing = page.getByRole("checkbox", { name: "Email: Bids closing in 72, 24 and 6 hours" });
  await closing.click();
  await expect(closing).not.toBeChecked();
  await expect(page.getByText("Saved.")).toBeVisible();
  await page.reload();
  await expect(closing).not.toBeChecked();
  await page.setViewportSize({ width: 390, height: 800 });
  await fits(page);
  await page.setViewportSize({ width: 1280, height: 720 });

  // A bid that closes in 20 hours is sent for approval.
  const number = `GEM/2026/B/7${key}`;
  const bid = await send(page, "POST", "/bids", { bid_number: number, title: `Office Chair ${key}`, closes_at: new Date(Date.now() + 20 * 3_600_000).toISOString() });
  await send(page, "POST", `/bids/${bid.id}/transition`, { action: "shortlist", from_status: "NEW", reason: "Test" });
  await send(page, "PUT", `/bids/${bid.id}/owner`, { owner_id: (await send(page, "GET", "/auth/me")).id });
  await send(page, "POST", `/bids/${bid.id}/transition`, { action: "request_decision", from_status: "SHORTLISTED", reason: "Test" });

  // The manager gets it by email with a link, and under the bell.
  await expect.poll(() => mails(boss).slice(1).join("\n"), { timeout: 90_000, intervals: [1000] }).toContain(number);
  expect(mails(boss).slice(1).join("\n")).toContain(`/bids/${bid.id}`);
  // The executive turned the deadline email off, but still sees the alert in the app.
  await expect.poll(async () => JSON.stringify(await send(page, "GET", "/notifications")), { timeout: 60_000 }).toContain(`${number} closes in`);
  await page.waitForTimeout(3000);
  expect(mails(staff).join("\n")).not.toContain("closes in");

  await logIn(page, boss);
  await page.getByRole("button", { name: /^Notifications, [1-9]/ }).click();
  await page.getByRole("menuitem").filter({ hasText: number }).first().click();
  await expect(page).toHaveURL(new RegExp(`/bids/${bid.id}`));
});
