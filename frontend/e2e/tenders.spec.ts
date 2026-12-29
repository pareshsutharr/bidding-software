import { expect, test, type Page } from "@playwright/test";

async function logIn(page: Page, who: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

test("keyword to inbox to board, and rejected and back", async ({ page }) => {
  const id = String(Date.now()).slice(-8);
  const word = `zebra${id}`;
  const add = async (number: string, title: string) => {
    await page.goto("/inbox");
    await page.getByRole("button", { name: "Add tender" }).click();
    const form = page.getByRole("dialog");
    await form.getByLabel("Bid number").fill(number);
    await form.getByLabel("Items").fill(title);
    await form.getByLabel("Closing time (IST)").fill("2030-01-15T15:00");
    await form.getByRole("button", { name: "Add tender" }).click();
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
  };
  await logIn(page, "executive");
  await add(`GEM/2026/B/1${id}`, `${word} sofa`);
  await add(`GEM/2026/B/2${id}`, `Repair of ${word} sofa`);

  await page.getByRole("link", { name: "Keywords & Criteria" }).click();
  await page.getByRole("button", { name: "Add keyword" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Keyword", { exact: true }).fill(word);
  await dialog.getByLabel("How to match").selectOption("exact");
  await dialog.getByLabel(/Leave out/).fill("repair, branded");
  await dialog.getByRole("button", { name: "Save keyword" }).click();
  const row = page.getByRole("listitem").filter({ hasText: word });
  await expect(row.getByText("1 tender matches")).toBeVisible({ timeout: 45_000 });
  await expect(row.getByText("Leave out:")).toBeVisible();
  await expect(row.getByText("repair", { exact: true })).toBeVisible();
  await expect(row.getByText("branded", { exact: true })).toBeVisible();

  await page.goto(`/bids?q=${word}`);
  await expect(page.getByText(`Matched: exact word "${word}"`)).toHaveCount(1);
  await page.getByRole("link", { name: `${word} sofa`, exact: true }).click();
  await page.getByRole("tab", { name: "Scoring" }).click();
  await expect(page.getByRole("row", { name: /Keyword match/ })).toContainText("20 of 20");
  await expect(page.getByRole("row", { name: /Minimum turnover/ })).toContainText("Needs info");

  await page.getByRole("button", { name: "Shortlist" }).click();
  await page.getByRole("link", { name: "My Tenders" }).click();
  await expect(page.getByRole("region", { name: "Accepted" })).toBeVisible();
  await page.getByRole("tab", { name: "Table" }).click();
  await expect(page.getByRole("columnheader", { name: "Owner" })).toBeVisible();

  await page.goto("/keywords");
  page.on("dialog", (d) => d.accept());
  await page.getByRole("button", { name: `Delete ${word}` }).click();
  await expect(page.getByRole("button", { name: `Delete ${word}` })).toHaveCount(0);
});

test("reject needs a reason, and a rejected tender can come back", async ({ page }) => {
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Tender Inbox" }).click();
  const reject = page.getByRole("button", { name: /^Reject GEM/ }).first();
  const number = (await reject.getAttribute("aria-label"))!.slice(7);
  await reject.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: /Reject|Confirm/ })).toBeDisabled();
  await dialog.getByLabel("Reason").fill("Outside our range");
  await dialog.getByRole("button", { name: /Reject|Confirm/ }).click();
  await expect(page.getByText(`${number} moved to Rejected.`)).toBeVisible();
  await page.goto(`/bids?closing=all&q=${encodeURIComponent(number)}`);
  await expect(page.locator("tbody").getByText("Excluded")).toBeVisible();
  await page.locator("tbody a").first().click();
  await page.getByRole("button", { name: "Restore" }).click();
  await expect(page.getByText("Bid is now: New")).toBeVisible();
});

test("criteria must add up to 100, and only an admin can change them", async ({ page }) => {
  await logIn(page, "executive");
  await page.goto("/keywords");
  await expect(page.getByLabel("Points for EMD amount")).toBeDisabled();
  await page.getByRole("button", { name: "Demo Executive" }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/login/);
  await logIn(page, "admin");
  await page.goto("/keywords");
  await page.getByLabel("Points for EMD amount").fill("9");
  await expect(page.getByText("104 of 100 points")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save profile and criteria" })).toBeDisabled();
});

test("every new page fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await logIn(page, "manager");
  for (const [path, name] of [["/", "Dashboard"], ["/inbox", "Tender Inbox"], ["/my-tenders", "My Tenders"], ["/rejected", "Rejected & Auctions"], ["/scoring", "Tender Scoring"], ["/keywords", "Keywords & Criteria"], ["/activity", "Activity Log"]]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), path).toBeLessThanOrEqual(0);
  }
  await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("link", { name: "Tender Inbox" }).click();
  await expect(page).toHaveURL(/inbox/);
});
