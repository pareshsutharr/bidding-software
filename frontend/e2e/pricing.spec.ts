import { expect, test } from "@playwright/test";
import { addBid, choose, DESK, fits, logIn, next, PHONE, section, step } from "./app";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.

test("choose a product, enter a price, set limits and approve", async ({ page }) => {
  test.setTimeout(180_000);
  const id = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/4${id}`;
  const chair = `Revolving Chair ${id}`;
  page.on("dialog", (d) => d.accept());

  // The executive loads our products. The purchase price in the file is not theirs to save.
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Products & prices" }).click();
  const csv = `Code,Name,Category,Brand,GST %,Seat width,Warranty,Purchase price\nCH-${id},${chair},Revolving Chair,Acme,18,500 mm,3 years,700\nBAD-${id},Bad tax,,,0.18,,,\n`;
  await page.getByLabel("Choose a catalogue file").setInputFiles([{ name: "list.csv", mimeType: "text/csv", buffer: Buffer.from(csv) }]);
  await expect(page.getByText("1 added, 0 changed, 0 already the same, 1 not read")).toBeVisible();
  await expect(page.getByText(/purchase prices in this file were not saved/)).toBeVisible();
  await expect(page.getByText(/Write 18/)).toBeVisible();
  await page.getByLabel("Search the catalogue").fill(id);
  await expect(page.getByText("1 product", { exact: true })).toBeVisible();
  await expect(page.getByText("Seat width: 500 mm · Warranty: 3 years")).toBeVisible();

  // A bid whose PDF lists one item with its specifications. After "Accept" the item is listed by itself.
  const bid = await addBid(page, number);
  const url = `/bids/${bid}`;
  await page.getByLabel("Add a PDF to this bid").setInputFiles([{ name: "bid.pdf", mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`, "Items: Revolving Chair", "Bid end: 04-01-2030 15:00", `Line: ${chair} x 10`, "Spec: Seat width = minimum 450 mm", "Spec: Warranty = 5 years", "Documents: Bidder Turnover") }]);
  await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read by AI .* 1 page/)).toBeVisible({ timeout: 45_000 });
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await step(page, "Price");
  const items = section(page, "Items");
  await items.getByText("2 specifications of the buyer").click();
  await expect(items.getByText("minimum 450 mm")).toBeVisible();
  await expect(items.getByLabel("Quantity")).toHaveValue("10");

  // A difference is never hidden: it needs a reason, and it stays on the page.
  await page.getByRole("button", { name: `Choose product for ${chair}` }).click();
  await page.getByRole("button", { name: `Compare ${chair}` }).click();
  await expect(page.getByLabel("Result for Seat width")).toHaveValue("exceeds");
  await expect(page.getByLabel("Result for Warranty")).toHaveValue("deviates");
  await page.getByLabel(/Why is this acceptable/).fill("We add two years at our cost");
  await page.getByRole("button", { name: "Confirm this product" }).click();
  await page.getByText("Our products", { exact: true }).click();
  await expect(page.getByText("Different from what the buyer asks, or not known: Warranty")).toBeVisible();
  await expect(page.getByText("Note: We add two years at our cost")).toBeVisible();

  // The one paper, put together at once instead of a few seconds later.
  await step(page, "Papers");
  await section(page, "Missing papers").getByRole("button", { name: "Upload for Bidder Turnover" }).click();
  await page.getByLabel("Document file").setInputFiles([{ name: "turnover.pdf", mimeType: "application/pdf", buffer: pdf("Turnover") }]);
  await expect(section(page, "Ready papers").getByText("Bidder Turnover").first()).toBeVisible();
  await expect(section(page, "Submission package").getByText("Up to date")).toBeVisible({ timeout: 60_000 });

  // The manager approves the bid and enters the company's charges once.
  await logIn(page, "manager");
  await page.goto(url);
  await next(page).getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("Preparing", { exact: true })).toBeVisible();
  await page.goto("/rates");
  for (const [label, value] of [["Overhead %", "5"], ["Finance cost % a year", "12"], ["Days the EMD is held", "120"], ["Days the ePBG is held", "400"], ["GeM charge %", "1"]]) await page.getByLabel(label).fill(value);
  await page.getByRole("button", { name: "Save charges" }).click();
  await expect(page.getByText("Charges saved.")).toBeVisible();

  // The executive enters the price. Nothing about cost is on the page or in what the server sends.
  const sent: string[] = [];
  page.on("response", async (r) => { if (r.url().includes("/api/")) sent.push(`${r.url()} ${await r.text().catch(() => "")}`); });
  await logIn(page, "executive");
  await page.goto(url);
  await next(page).getByRole("button", { name: "Enter the price" }).click();
  await page.getByLabel("Our rate (₹)").fill("1000");
  await expect(section(page, "Our price").getByText("₹10,000", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Our costs")).toHaveCount(0);
  await expect(page.getByLabel("Lowest")).toHaveCount(0);
  await page.getByRole("button", { name: "Save and send to the manager" }).click();
  await expect(page.getByText("The price was sent to the manager.")).toBeVisible();
  await expect(page.getByText("Price waiting for approval").first()).toBeVisible();
  await expect(next(page).getByText("Waiting for a manager")).toBeVisible();
  await page.goto("/");
  await page.goto("/my-tenders");
  await expect(section(page, "Waiting for a manager").getByText(number)).toBeVisible();
  expect(sent.length).toBeGreaterThan(5);
  expect(sent.filter((s) => /floor|ceiling|overhead|"margin/.test(s))).toEqual([]);
  page.removeAllListeners("response");

  // The manager enters costs and limits, sees the margin, and must explain a price below the limit.
  await logIn(page, "manager");
  await page.goto(url);
  await expect(next(page).getByRole("heading", { name: "Approve the price" })).toBeVisible();
  await page.getByLabel("Lowest").fill("1050");
  await page.getByLabel("Highest").fill("1300");
  await expect(page.getByText("Item 1 is below your lowest rate.")).toBeVisible();
  await page.getByText("Our costs", { exact: true }).click();
  await page.getByLabel("Purchase", { exact: true }).fill("700");
  await page.getByRole("button", { name: "Save without approving" }).click();
  await expect(page.getByText("The margin cannot be worked out yet.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Fill empty costs with 0" }).click();
  await page.getByLabel("EMD we pay (₹)").fill("0");
  await page.getByLabel("ePBG %").fill("5");
  await page.getByRole("button", { name: "Save without approving" }).click();
  await expect(page.getByText(/At the saved price:/)).toBeVisible();
  await page.getByText("Reverse auction sheet").click();
  await page.getByLabel("Step in ₹").fill("100");
  await page.getByRole("button", { name: "Show the sheet" }).click();
  await expect(page.getByText(/already below them/)).toBeVisible();

  await page.setViewportSize(PHONE); // approvals must work on a phone
  await fits(page);
  await page.getByRole("button", { name: "Approve ₹10,000" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Entry order for a new buyer");
  await page.getByRole("dialog").getByRole("button", { name: "Approve outside the limits" }).click();
  await expect(page.getByText("Price approved. The bid is ready to submit.")).toBeVisible();
  await expect(page.getByText("Ready to submit").first()).toBeVisible();
  await step(page, "Price");
  await expect(page.getByText(/Approved by Demo Manager/)).toBeVisible();
  await page.setViewportSize(DESK);

  // Sending it back lets the same price be approved again.
  await choose(page, "More actions", "Send back");
  await page.getByRole("dialog").getByLabel("Reason").fill("Second look");
  await page.getByRole("dialog").getByRole("button", { name: "Send back" }).click();
  await expect(page.getByText("This bid is now: Price waiting for approval")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve ₹10,000" })).toBeEnabled();
  await step(page, "History");
  await expect(page.getByText("“Entry order for a new buyer”")).toBeVisible();

  await logIn(page, "executive");
  await page.goto(`${url}?tab=activity`);
  await expect(page.getByText("Price version 1 approved: ₹10,000")).toBeVisible();
  await expect(page.getByText("“Second look”")).toBeVisible();
  await expect(page.getByText("Entry order for a new buyer")).toHaveCount(0);
});

test("past prices are added, and the pricing pages fit a phone", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await logIn(page, "manager");
  const item = `Steel Almirah ${String(Date.now()).slice(-8)}`;
  await page.goto("/past-prices");
  await page.getByRole("button", { name: "Add result" }).click();
  await page.getByLabel("Item", { exact: true }).fill(item);
  await page.getByLabel("Quantity").fill("20");
  await page.getByLabel("Date of result").fill("2026-06-01");
  await page.getByLabel("L1 rate").fill("8,450.50");
  await page.getByRole("button", { name: "Save result" }).click();
  await expect(page.getByText("Result added.")).toBeVisible();
  await page.getByLabel("Search past prices").fill(item);
  await expect(page.getByRole("row").filter({ hasText: item }).getByText("₹8,450.5")).toBeVisible();
  for (const path of ["/past-prices", "/catalogue", "/rates"]) {
    await page.goto(path);
    await fits(page, path);
  }
});
