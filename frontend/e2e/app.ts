import { expect, type Page } from "@playwright/test";

export const PASSWORD = "demo-password-123";
export const HEADERS = { "X-Requested-With": "gem-bids" };

/** The Home page, which greets the person by the first name. */
export const home = (page: Page) => page.getByRole("heading", { name: /^Hello, / });

export async function enterPassword(page: Page, email: string) {
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
}
export async function logIn(page: Page, who: string) {
  await enterPassword(page, who.includes("@") ? who : `${who}@example.com`);
  await expect(home(page)).toBeVisible();
}

/** Steps that another browser test already clicks through are done with the same requests the pages send. */
export async function send(page: Page, method: string, path: string, data?: unknown) {
  const r = await page.request.fetch(`/api${path}`, { method, data, headers: HEADERS });
  expect(r.ok(), `${method} ${path}: ${await r.text()}`).toBeTruthy();
  return r.status() === 204 ? null : r.json();
}

/** Nothing sticks out at the side, so nobody has to scroll sideways. */
export async function fits(page: Page, what?: string) {
  await page.waitForTimeout(500);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), what).toBeLessThanOrEqual(0);
}
export const PHONE = { width: 390, height: 844 };
export const DESK = { width: 1280, height: 800 };

/** The card at the top of a bid, with the one thing to do now. */
export const next = (page: Page) => page.getByRole("region", { name: "Next step" });
export const section = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
export const step = (page: Page, name: string) => page.getByRole("tablist", { name: "Steps of this bid" }).getByRole("tab", { name: new RegExp(name) }).click();

/** Opens a menu and presses one of its entries. */
export async function choose(page: Page, menu: string, entry: string) {
  await page.getByRole("button", { name: menu, exact: true }).click();
  await page.getByRole("menuitem", { name: entry, exact: true }).click();
}

/** Types a bid in by hand, and ends on its page. */
export async function addBid(page: Page, number: string, fields: Record<string, string> = {}) {
  await page.goto("/inbox");
  await choose(page, "Add a bid", "Type it in");
  const form = page.getByRole("dialog");
  for (const [label, value] of Object.entries({ "Bid number": number, ...fields })) await form.getByLabel(label).fill(value);
  await form.getByRole("button", { name: "Add bid" }).click();
  await expect(page).toHaveURL(/\/bids\/\d+/);
  return /\/bids\/(\d+)/.exec(page.url())![1];
}
