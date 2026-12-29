import { createHmac } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

// Run this one alone: for a moment it makes the phone code a must for every manager and admin.
const PASSWORD = "demo-password-123";
test.use({ actionTimeout: 10_000 });

/** The code an authenticator app shows (RFC 6238). */
function codeOf(key: string, step: number) {
  const bits = [...key.replaceAll(" ", "")].map((c) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0")).join("");
  const moment = Buffer.alloc(8);
  moment.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)))).update(moment).digest();
  return String((digest.readUInt32BE(digest[19] & 15) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}
const now = () => Math.floor(Date.now() / 30_000);
const used: Record<string, number> = {};
/** The next code that was not used yet. It waits when even the coming one was used. */
async function freshCode(page: Page, key: string) {
  while ((used[key] ?? 0) > now()) await page.waitForTimeout(1000);
  used[key] = Math.max(now(), (used[key] ?? 0) + 1);
  return codeOf(key, used[key]);
}
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

async function password(page: Page, email: string) {
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
}
async function send(page: Page, method: string, path: string, data?: unknown) {
  const r = await page.request.fetch(`/api${path}`, { method, data, headers: { "X-Requested-With": "gem-bids" } });
  expect(r.ok(), `${method} ${path}: ${await r.text()}`).toBeTruthy();
  return r.status() === 204 ? null : r.json();
}
/** From the button to the recovery codes. */
async function setUp(page: Page) {
  await page.getByRole("button", { name: "Set up the phone code" }).click();
  await page.getByLabel("Your password for GeM Bids").fill(PASSWORD);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("img", { name: "QR code for the authenticator app" })).toBeVisible();
  const key = (await page.getByTestId("phone-key").textContent())!;
  await page.getByLabel("Now enter the 6-digit code the app shows").fill("000000");
  await page.getByRole("button", { name: "Turn on" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "That code is not right." })).toBeVisible();
  await page.getByLabel("Now enter the 6-digit code the app shows").fill(await freshCode(page, key));
  await page.getByRole("button", { name: "Turn on" }).click();
  const list = page.getByRole("region", { name: "Recovery codes" }).getByRole("listitem");
  await expect(list).toHaveCount(8);
  return { key, recovery: await list.allTextContents() };
}

test("phone code at login", async ({ page }) => {
  test.setTimeout(240_000);
  const id = String(Date.now()).slice(-8);
  const [boss, lead] = [`boss-${id}@gem-e2e.in`, `lead-${id}@gem-e2e.in`];
  const dashboard = page.getByRole("heading", { name: "Dashboard" });

  await password(page, "admin@example.com");
  await expect(dashboard).toBeVisible();
  await send(page, "POST", "/users", { name: `Boss ${id}`, email: boss, roles: ["manager", "admin"], password: PASSWORD });
  await send(page, "POST", "/users", { name: `Lead ${id}`, email: lead, roles: ["manager"], password: PASSWORD });

  // Set it up from the user menu.
  await password(page, boss);
  await page.getByRole("button", { name: `Boss ${id}` }).click();
  await page.getByRole("menuitem", { name: "Phone code: off" }).click();
  const { key, recovery } = await setUp(page);
  await page.getByRole("button", { name: "I have saved them" }).click();
  await expect(page.getByText("The phone code is on")).toBeVisible();
  await expect(page.getByText("8 of 8 recovery codes left.")).toBeVisible();

  // The password alone is no longer enough, also on a phone.
  await page.setViewportSize({ width: 390, height: 800 });
  await password(page, boss);
  const code = page.getByLabel("6-digit code from your phone");
  await expect(code).toBeFocused();
  await fits(page);
  await code.fill("000000");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "That code is not right" })).toBeVisible();
  await code.fill(await freshCode(page, key));
  await page.keyboard.press("Enter");
  await expect(dashboard).toBeVisible();

  // Without the phone, a recovery code works once.
  await password(page, boss);
  await page.getByRole("button", { name: "I do not have my phone" }).click();
  await page.getByLabel("Recovery code").fill(recovery[0].toLowerCase());
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(dashboard).toBeVisible();
  await page.goto("/phone-code");
  await expect(page.getByText("7 of 8 recovery codes left.")).toBeVisible();
  await fits(page);
  await page.setViewportSize({ width: 1280, height: 800 });

  // The company asks managers and admins for it: someone without it can do nothing else first.
  await page.goto("/settings");
  try {
    await page.getByLabel("Who must use a phone code at login").selectOption("deciders");
    await expect(page.getByText("Saved.")).toBeVisible();
    await password(page, lead);
    await expect(page.getByRole("heading", { name: "Set up the phone code first" })).toBeVisible();
    await expect(page.getByRole("navigation")).toHaveCount(0);
    await setUp(page);
    await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange"))); // back from saving them elsewhere
    await expect(page.getByRole("button", { name: "I have saved them" })).toBeVisible();
    await page.getByRole("button", { name: "I have saved them" }).click();
    await expect(dashboard).toBeVisible();
  } finally {
    await page.context().clearCookies();
    await send(page, "POST", "/auth/login", { email: boss, password: PASSWORD, code: recovery[1] });
    await send(page, "PUT", "/login-rules", { phone_code_for: "nobody" });
  }

  // An admin helps someone who lost the phone.
  await page.goto("/settings");
  await expect(page.getByRole("listitem").filter({ hasText: lead })).toContainText("Phone code on");
  await page.getByRole("button", { name: `Edit Lead ${id}` }).click();
  await page.getByRole("checkbox", { name: "Turn off their phone code" }).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: lead })).toContainText("Phone code off");
  await password(page, lead);
  await expect(dashboard).toBeVisible();
});

test("a failed backup stays visible to an admin", async ({ page }) => {
  const warning = "The backup of 28 Dec 2026, 02:00 IST failed. The database could not be saved. There is no good backup.";
  const failed = { id: 1, ok: false, message: "The database could not be saved.", filename: null, size_bytes: null, new_files: null, created_at: "2026-12-27T20:30:00Z" };
  await page.route("**/api/backups", (route) => route.fulfill({ json: { state: "failed", warning, warn_hours: 48, last_good: null, reports: [failed] } }));
  await password(page, "admin@example.com");
  await expect(page.getByRole("status").filter({ hasText: "could not be saved" })).toBeVisible();
  await page.getByRole("link", { name: "See the backups" }).click();
  await expect(page.getByRole("tab", { name: "Backups" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("region", { name: "Last backups" }).getByText("Failed")).toBeVisible();
  await password(page, "manager@example.com");
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByText("could not be saved")).toHaveCount(0);
});
