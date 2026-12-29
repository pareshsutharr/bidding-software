import { expect, test, type Page } from "@playwright/test";
import { pdf } from "./pdf";

const PASSWORD = "demo-password-123";

async function logIn(page: Page, who: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

async function logOut(page: Page, name: string) {
  await page.getByRole("button", { name }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/login/);
}

test("a bid goes from upload to approval, and a material change sends it back", async ({ page }) => {
  const number = `GEM/2026/B/${String(Date.now()).slice(-9)}`;

  await logIn(page, "executive");
  await page.getByRole("link", { name: "Uploads", exact: true }).click();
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

  await page.getByRole("button", { name: "Edit details" }).click();
  await page.getByLabel("Item", { exact: true }).fill("Office chairs");
  await page.getByLabel("Quantity").fill("1500");
  await page.getByLabel("Estimated value").fill("1234567.50");
  await page.getByLabel("Closing time (IST)").fill("2030-01-15T15:00");
  await page.getByLabel("Reason for the change").fill("Read from the PDF");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("₹12,34,567.5")).toBeVisible();
  await expect(page.getByText(/15 Jan 2030, 15:00 IST/).first()).toBeVisible();

  await page.getByRole("button", { name: "Shortlist" }).click();
  await page.getByRole("button", { name: "Send for approval" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Send for approval" })).toBeDisabled();
  await dialog.getByLabel("Reason").fill("Go: standard product");
  await dialog.getByRole("button", { name: "Send for approval" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Awaiting go decision").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
  const bidUrl = page.url();
  await logOut(page, "Demo Executive");

  await logIn(page, "manager");
  await expect(page.getByRole("region", { name: "Waiting for approval" })).toBeVisible();
  await page.goto(bidUrl);
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Not complete yet: documents and catalogue match.")).toBeVisible();

  await page.getByRole("button", { name: "Edit details" }).click();
  await page.getByLabel("Quantity").fill("3000");
  await page.getByLabel("Reason for the change").fill("Corrigendum 1");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("An important term changed")).toBeVisible();
  await page.getByRole("tab", { name: /Versions/ }).click();
  await expect(page.getByText("Quantity: 1,500 → 3,000")).toBeVisible();
  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(page.getByText("Preparing → Awaiting go decision")).toBeVisible();
  await expect(page.getByText("“Go: standard product”")).toBeVisible();
  await logOut(page, "Demo Manager");

  await logIn(page, "executive");
  await page.getByRole("button", { name: /Notifications, [1-9]/ }).click();
  await expect(page.getByText(`${number} changed: quantity`)).toBeVisible();
});

test("the bid list searches, filters, sorts and works from the keyboard", async ({ page }) => {
  await logIn(page, "executive");
  await page.getByRole("link", { name: "All bids", exact: true }).click();
  await expect(page.getByRole("heading", { name: "All bids" })).toBeVisible(); // keys work once the page is open
  await page.keyboard.press("/");
  await page.keyboard.type("chair");
  await expect(page).toHaveURL(/q=chair/);
  await expect(page.locator("tbody tr").first()).toContainText(/chair/i);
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
  await expect(page.getByText("Only an admin can change settings.")).toBeVisible();
  await logOut(page, "Demo Executive");
  await logIn(page, "admin");
  await page.goto("/settings");
  await expect(page.getByText("manager@example.com")).toBeVisible();
  await page.getByRole("tab", { name: "Bid sources" }).click();
  await expect(page.getByRole("region", { name: "Fetch bids, through Apify" })).toBeVisible();
  await page.goto("/bids?status=GO_PENDING&closing=all");
  await page.locator("tbody a").first().click();
  await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
});

test("approvals work on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await logIn(page, "manager");
  await page.getByRole("region", { name: "Waiting for approval" }).getByRole("link").first().click();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
