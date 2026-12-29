import { expect, test, type Page } from "@playwright/test";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.
test.use({ actionTimeout: 10_000 });

async function logIn(page: Page, who: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}
async function logOut(page: Page, name: string) {
  await page.getByRole("button", { name }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/login/);
}

test("match a product, propose a rate, set limits and approve", async ({ page }) => {
  test.setTimeout(180_000);
  const id = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/4${id}`;
  const chair = `Revolving Chair ${id}`;
  page.on("dialog", (d) => d.accept());

  // The executive loads the catalogue. The purchase price in the file is not theirs to save.
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Catalogue", exact: true }).click();
  const csv = `Code,Name,Category,Brand,GST %,Seat width,Warranty,Purchase price\nCH-${id},${chair},Revolving Chair,Acme,18,500 mm,3 years,700\nBAD-${id},Bad tax,,,0.18,,,\n`;
  await page.getByLabel("Choose a catalogue file").setInputFiles([{ name: "list.csv", mimeType: "text/csv", buffer: Buffer.from(csv) }]);
  await expect(page.getByText("1 added, 0 changed, 0 already the same, 1 not read")).toBeVisible();
  await expect(page.getByText(/purchase prices in this file were not saved/)).toBeVisible();
  await expect(page.getByText(/Write 18/)).toBeVisible();
  await page.getByLabel("Search the catalogue").fill(id);
  await expect(page.getByText("1 product", { exact: true })).toBeVisible();
  await expect(page.getByText("Seat width: 500 mm · Warranty: 3 years")).toBeVisible();

  // A tender whose PDF lists one item with its specifications.
  await page.goto("/inbox");
  await page.getByRole("button", { name: "Add tender" }).click();
  await page.getByRole("dialog").getByLabel("Bid number").fill(number);
  await page.getByRole("dialog").getByRole("button", { name: "Add tender" }).click();
  await page.getByRole("button", { name: "Shortlist" }).click();
  await expect(page.getByText("Bid is now: Shortlisted")).toBeVisible();
  const url = page.url().split("?")[0];
  await page.getByRole("tab", { name: /^Documents/ }).click();
  await page.getByLabel("Add a PDF to this tender").setInputFiles([{ name: "bid.pdf", mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`, "Items: Revolving Chair", "Bid end: 04-01-2030 15:00", `Line: ${chair} x 10`, "Spec: Seat width = minimum 450 mm", "Spec: Warranty = 5 years", "Documents: ISO certificate") }]);
  await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read .* 1 page/)).toBeVisible({ timeout: 45_000 });

  await page.goto(`${url}?tab=catalogue`);
  await page.getByRole("button", { name: "Use the 1 item found in the PDF" }).click();
  await expect(page.getByText("Seat width: minimum 450 mm · Warranty: 5 years")).toBeVisible();
  await expect(page.getByRole("button", { name: "Catalogue match complete" })).toBeDisabled();
  await page.getByRole("button", { name: `Choose product for ${chair}` }).click();
  await page.getByRole("button", { name: `Compare ${chair}` }).click();
  await expect(page.getByLabel("Result for Seat width")).toHaveValue("exceeds");
  await expect(page.getByLabel("Result for Warranty")).toHaveValue("deviates");
  await page.getByLabel(/Why is this acceptable/).fill("We add two years at our cost");
  await page.getByRole("button", { name: "Confirm this product" }).click();
  await expect(page.getByText("Confirmed", { exact: true })).toBeVisible();
  await expect(page.getByText("Different", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Catalogue match complete" }).click();
  await expect(page.getByText("The catalogue match is complete.", { exact: false })).toBeVisible();

  // Documents: nothing to prove here, so one paper is confirmed and packed.
  await page.goto(`${url}?tab=requirements`);
  const need = page.getByRole("listitem").filter({ hasText: "ISO certificate" }).first();
  await need.getByRole("button", { name: /^Upload/ }).click();
  await page.getByLabel("Document file").setInputFiles([{ name: "iso.pdf", mimeType: "application/pdf", buffer: pdf("ISO") }]);
  await expect(need.getByText("Available")).toBeVisible();
  await page.getByRole("tab", { name: "Submission Package" }).click();
  await page.getByRole("button", { name: "Make the package" }).click();
  await expect(page.getByText("Up to date")).toBeVisible();
  await page.getByRole("button", { name: "Send for approval" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Good fit");
  await page.getByRole("dialog").getByRole("button", { name: "Send for approval" }).click();
  await expect(page.getByText("Bid is now: Awaiting go decision")).toBeVisible();
  await logOut(page, "Demo Executive");

  // The manager approves the tender and sets the company's charges.
  await logIn(page, "manager");
  await page.goto(url);
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Bid is now: Preparing")).toBeVisible();
  await page.goto("/rates");
  await page.getByRole("tab", { name: "Company charges" }).click();
  for (const [label, value] of [["Overhead %", "5"], ["Finance cost % a year", "12"], ["Days the EMD is held", "120"], ["Days the ePBG is held", "400"], ["GeM charge %", "1"]]) await page.getByLabel(label).fill(value);
  await page.getByRole("button", { name: "Save charges" }).click();
  await expect(page.getByText("Charges saved.")).toBeVisible();
  await logOut(page, "Demo Manager");

  // The executive proposes. Nothing about cost is on the page or in what the server sends.
  const sent: string[] = [];
  page.on("response", async (r) => { if (r.url().includes("/api/")) sent.push(`${r.url()} ${await r.text().catch(() => "")}`); });
  await logIn(page, "executive");
  await page.goto(`${url}?tab=rate`);
  await expect(page.getByText(`${chair}: Warranty`)).toBeVisible();
  await expect(page.getByText("No past prices for similar items", { exact: false })).toBeVisible();
  await page.getByLabel(`1. ${chair}`).fill("1000");
  await expect(page.getByText("₹10,000", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Save rates" }).click();
  await expect(page.getByText("Version 1: ₹10,000")).toBeVisible();
  await expect(page.getByText("Costs and limits")).toHaveCount(0);
  await page.getByRole("button", { name: "Send for rate approval" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Send for rate approval" }).click();
  await expect(page.getByText("Bid is now: Awaiting rate approval")).toBeVisible();
  await logOut(page, "Demo Executive");
  expect(sent.length).toBeGreaterThan(5);
  expect(sent.filter((s) => /floor|ceiling|overhead|"margin/.test(s))).toEqual([]);

  // The manager enters costs and limits, sees the margin, and must explain a rate below the limit.
  await logIn(page, "manager");
  await page.goto(`${url}?tab=rate`);
  await expect(page.getByText("The margin cannot be worked out yet.", { exact: false })).toBeVisible();
  await page.getByLabel("Purchase", { exact: true }).fill("700");
  await page.getByRole("button", { name: "Fill empty costs with 0" }).click();
  await page.getByLabel("Lowest rate, with GST").fill("1050");
  await page.getByLabel("Highest rate, with GST").fill("1300");
  await page.getByLabel("EMD we pay (₹)").fill("0");
  await page.getByLabel("ePBG %").fill("5");
  await page.getByRole("button", { name: "Save costs and limits" }).click();
  await expect(page.getByText(/Margin at this rate:/)).toBeVisible();
  await expect(page.getByText("Item 1 is below your lowest rate.", { exact: false })).toBeVisible();
  await page.getByText("Reverse auction sheet").click();
  await page.getByLabel("Step in ₹").fill("100");
  await page.getByRole("button", { name: "Show the sheet" }).click();
  await expect(page.getByText(/already below them/)).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 }); // approvals must work on a phone
  await page.waitForTimeout(500);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "Approve ₹10,000" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Entry order for a new buyer");
  await page.getByRole("dialog").getByRole("button", { name: "Approve outside the limits" }).click();
  await expect(page.getByText(/Approved by Demo Manager/)).toBeVisible();
  await expect(page.getByText("Ready to submit").first()).toBeVisible();
  await page.setViewportSize({ width: 1280, height: 800 });

  // Sending it back lets the same rate be approved again.
  await page.getByRole("button", { name: "Send back" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Second look");
  await page.getByRole("dialog").getByRole("button", { name: "Send back" }).click();
  await expect(page.getByText("Bid is now: Awaiting rate approval")).toBeVisible();
  await expect(page.getByText("Approved before")).toBeVisible();
  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(page.getByText("“Entry order for a new buyer”")).toBeVisible();
  await logOut(page, "Demo Manager");

  await logIn(page, "executive");
  await page.goto(`${url}?tab=activity`);
  await expect(page.getByText("Rates version 1 approved: ₹10,000")).toBeVisible();
  await expect(page.getByText("Entry order for a new buyer")).toHaveCount(0);
});

test("past prices are added, and the pricing pages fit a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await logIn(page, "manager");
  const item = `Steel Almirah ${String(Date.now()).slice(-8)}`;
  await page.goto("/past-prices");
  await page.getByRole("button", { name: "Add result" }).click();
  await page.getByLabel("Item", { exact: true }).fill(item);
  await page.getByLabel("Quantity").fill("20");
  await page.getByLabel("Date of result").fill("2026-06-01");
  await page.getByLabel("L1 rate").fill("8,450.50");
  await page.getByRole("button", { name: "Save result" }).click();
  await page.getByLabel("Search past prices").fill(item);
  await expect(page.getByRole("row").filter({ hasText: item }).getByText("₹8,450.5")).toBeVisible();
  for (const path of ["/past-prices", "/catalogue", "/rates"]) {
    await page.goto(path);
    await page.waitForTimeout(700);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), path).toBeLessThanOrEqual(0);
  }
});
