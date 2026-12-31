import { expect, test } from "@playwright/test";
import { addBid, choose, fits, logIn, next, PHONE, section, send, step } from "./app";
import { pdf } from "./pdf";

test("a bid goes from upload to approval, and an important change asks for it again", async ({ page }) => {
  const number = `GEM/2026/B/${String(Date.now()).slice(-9)}`;

  await logIn(page, "executive");
  await page.getByRole("link", { name: "Find bids" }).click();
  await page.getByRole("link", { name: "Upload files", exact: true }).click();
  await page.getByLabel("Choose bid files").setInputFiles([
    { name: "bid.pdf", mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`) },
    { name: "broken.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 broken") },
  ]);
  const broken = page.getByRole("listitem").filter({ hasText: "broken.pdf" }).first();
  await expect(broken.getByText("could not be opened")).toBeVisible();
  await broken.getByRole("button", { name: "Dismiss" }).click();
  await expect(broken.getByText("Dismissed")).toBeVisible();
  await page.getByRole("link", { name: number }).click();
  await expect(page.getByRole("heading", { name: "Item not known" })).toBeVisible();

  await choose(page, "More actions", "Edit details");
  await page.getByLabel("Item", { exact: true }).fill("Office chairs");
  await page.getByLabel("Quantity").fill("1500");
  await page.getByLabel("Estimated value").fill("1234567.50");
  await page.getByLabel("Closing time (IST)").fill("2030-01-15T15:00");
  await page.getByLabel("Reason for the change").fill("Read from the PDF");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("₹12,34,567.5")).toBeVisible();
  await expect(page.getByText(/15 Jan 2030, 15:00 IST/).first()).toBeVisible();

  // One press: the bid is ours to work on, and the managers are asked.
  await expect(next(page).getByText("A manager is asked to approve it.")).toBeVisible();
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(page.getByText("The managers are asked to approve it.")).toBeVisible();
  await expect(page.getByText("Waiting for approval", { exact: true }).first()).toBeVisible();
  await expect(next(page).getByRole("heading", { name: "Add the bid PDF" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
  const bidUrl = page.url();
  await page.getByRole("button", { name: "Demo Executive" }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/login/);

  await logIn(page, "manager");
  await page.goto(bidUrl);
  await next(page).getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("Preparing", { exact: true })).toBeVisible();

  await choose(page, "More actions", "Edit details");
  await page.getByLabel("Quantity").fill("3000");
  await page.getByLabel("Reason for the change").fill("Corrigendum 1");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(next(page).getByRole("heading", { name: "Approve this bid again" })).toBeVisible();
  await next(page).getByRole("button", { name: "See what the buyer changed" }).click();
  await expect(section(page, "Versions").getByText("Quantity: 1,500 → 3,000")).toBeVisible();
  await expect(section(page, "Activity").getByText("Preparing → Waiting for approval")).toBeVisible();

  await logIn(page, "executive");
  await page.getByRole("button", { name: /Notifications, [1-9]/ }).click();
  await expect(page.getByText(`${number} changed: quantity`)).toBeVisible();
});

test("the bid list searches, filters, sorts and works from the keyboard", async ({ page }) => {
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Find bids" }).click();
  await page.getByRole("link", { name: "All bids", exact: true }).click();
  await expect(page.getByRole("heading", { name: "All bids" })).toBeVisible(); // keys work once the page is open
  await page.keyboard.press("/");
  await page.keyboard.type("chair");
  await expect(page).toHaveURL(/q=chair/);
  await expect(page.locator("tbody tr").first()).toContainText(/chair/i);
  await page.getByRole("button", { name: "More filters" }).click();
  await page.getByLabel("State", { exact: true }).selectOption("Gujarat");
  await expect(page).toHaveURL(/state=Gujarat/);
  await expect(page.locator("tbody tr").first()).toContainText("Gujarat");
  await page.getByRole("button", { name: "Estimated value" }).click();
  await expect(page).toHaveURL(/sort=estimated_value/);
  await page.locator("h1").click();
  await page.keyboard.press("j");
  await page.keyboard.press("x");
  await expect(page.getByText("1 selected")).toBeVisible();
  await page.getByLabel("State", { exact: true }).selectOption("");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(page.getByLabel(/Search/)).toHaveValue("");
});

test("settings are for admins, and an admin cannot decide bids", async ({ page }) => {
  await logIn(page, "executive");
  await page.goto("/settings");
  await expect(page.getByRole("link", { name: /^Keywords/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /^People/ })).toHaveCount(0);
  await page.goto("/settings?tab=users");
  await expect(page.getByText("Only an admin can change this.")).toBeVisible();
  const id = await addBid(page, `GEM/2026/B/2${String(Date.now()).slice(-8)}`, { Items: "Office chairs" });
  await send(page, "POST", `/bids/${id}/accept`, {});

  await logIn(page, "admin");
  await page.goto("/settings");
  await page.getByRole("link", { name: /^People/ }).click();
  await expect(page.getByText("manager@example.com")).toBeVisible();
  await page.getByRole("link", { name: "Settings", exact: true }).last().click();
  await page.getByRole("link", { name: /^Fetching bids/ }).click();
  await expect(page.getByRole("region", { name: "Fetch bids, through Apify" })).toBeVisible();
  await page.goto(`/bids/${id}`);
  await expect(page.getByText("Waiting for approval", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^(Approve|Accept|Not for us|Reject)/ })).toHaveCount(0);
});

test("approvals work on a phone, and a manager can say no with a reason", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await logIn(page, "executive");
  const key = String(Date.now()).slice(-8);
  const closes_at = new Date(Date.now() + 40 * 3_600_000).toISOString();
  const [yes, no] = await Promise.all([1, 2].map((n) => send(page, "POST", "/bids", { bid_number: `GEM/2026/B/${n}${key}`, title: `Office chairs ${n}`, closes_at })));
  for (const bid of [yes, no]) await send(page, "POST", `/bids/${bid.id}/accept`, {});
  await logIn(page, "manager");
  await page.goto(`/bids/${yes.id}`);
  await fits(page);
  await next(page).getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("Preparing", { exact: true })).toBeVisible();
  await page.goto(`/bids/${no.id}`);
  await next(page).getByRole("button", { name: "Reject" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
  await dialog.getByLabel("Reason").fill("Too small for us");
  await dialog.getByRole("button", { name: "Reject" }).click();
  await expect(page.getByRole("heading", { name: "This bid was rejected" })).toBeVisible();
  await expect(page.getByText("Reason: Too small for us")).toBeVisible();
  await step(page, "Check");
  await fits(page);
});

test("a file added while the list is still loading shows up at once", async ({ page }) => {
  await logIn(page, "executive");
  let slow = true;
  await page.route("**/api/uploads", async (route) => {
    if (route.request().method() !== "GET" || !slow) return route.continue();
    slow = false;
    const before = await route.fetch(); // the list from before the upload, which arrives after it
    await page.waitForTimeout(2500);
    await route.fulfill({ response: before }).catch(() => {}); // the page may no longer want it
  });
  await page.goto("/uploads");
  const name = `early-${Date.now()}.pdf`;
  await page.getByLabel("Choose bid files").setInputFiles([{ name, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 broken") }]);
  const row = page.getByRole("listitem").filter({ hasText: name });
  await expect(row.getByText("could not be opened")).toBeVisible({ timeout: 7000 });
  await row.getByRole("button", { name: "Dismiss" }).click();
  await expect(row.getByText("Dismissed")).toBeVisible();
  await page.unrouteAll({ behavior: "ignoreErrors" }); // the slow answer may still be on its way
});
