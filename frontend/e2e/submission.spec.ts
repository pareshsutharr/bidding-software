import { expect, test } from "@playwright/test";
import { choose, DESK, fits, logIn, next, PHONE, section, send, step } from "./app";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.
const istNow = (minutes = 0) => new Date(Date.now() + 5.5 * 3_600_000 + minutes * 60_000).toISOString().slice(0, 16);

test("from an uploaded PDF to a recorded submission and result", async ({ page }) => {
  test.setTimeout(180_000);
  const key = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/5${key}`;
  const table = `Side Table ${key}`;
  const chair = `Visitor Chair ${key}`;

  // Upload the bid PDF, find the bid, read it and accept it.
  await logIn(page, "executive");
  await page.goto("/uploads");
  await page.locator('input[type="file"]').first().setInputFiles([{ name: `bid-${key}.pdf`, mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`, `Items: ${chair}`, "Bid end: 04-01-2030 15:00", `Line: ${chair} x 10`, "Spec: Colour = black", `Line: ${table} x 2`, "Documents: Bidder Turnover") }]);
  await expect(page.getByText(number).first()).toBeVisible({ timeout: 45_000 });
  await page.getByRole("link", { name: number }).first().click();
  await expect(page).toHaveURL(/\/bids\/\d+/);
  const id = /bids\/(\d+)/.exec(page.url())![1];
  await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read by AI .* 1 page/)).toBeVisible({ timeout: 45_000 });
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(next(page).getByRole("heading", { name: "Add 1 missing paper" })).toBeVisible();

  // One product comes from our list. One press says that we supply the rest exactly as asked.
  await send(page, "POST", "/catalogue", { code: `V-${key}`, name: chair, gem_id: "5116877-1234", specs: [{ name: "Colour", value: "black" }] });
  await step(page, "Price");
  await page.getByRole("button", { name: `Choose product for ${chair}` }).click();
  await page.getByRole("button", { name: `Compare ${chair}` }).click();
  await page.getByRole("button", { name: "Confirm this product" }).click();
  await expect(section(page, "Items").getByText(chair)).toHaveCount(0);
  await page.getByRole("button", { name: "Yes, exactly as asked" }).click();
  await expect(page.getByText("2 products chosen.", { exact: false })).toBeVisible();
  await step(page, "Submit");
  await expect(page.getByText("The papers are not put together yet")).toBeVisible();
  await expect(page.getByRole("button", { name: "I submitted this bid on GeM" })).toHaveCount(0);

  // The last paper. The app puts the PDFs together by itself.
  await next(page).getByRole("button", { name: "Open the papers" }).click();
  await page.getByRole("button", { name: "Upload for Bidder Turnover" }).click();
  await page.getByLabel("Document file").setInputFiles([{ name: "turnover.pdf", mimeType: "application/pdf", buffer: pdf("Turnover") }]);
  await expect(section(page, "Submission package").getByText("Up to date")).toBeVisible({ timeout: 60_000 });

  // A manager can do the rest alone: approve the bid, then save and approve the price with one press.
  await logIn(page, "manager");
  await page.goto(`/bids/${id}`);
  await next(page).getByRole("button", { name: "Approve", exact: true }).click();
  await next(page).getByRole("button", { name: "Enter the price" }).click();
  await page.getByLabel("Our rate (₹)").first().fill("1180");
  await page.getByLabel("Our rate (₹)").last().fill("500");
  await expect(page.getByRole("button", { name: "Save and approve ₹12,800" })).toBeDisabled(); // the limits come first
  await page.getByRole("button", { name: "Use our rate for both" }).click();
  await page.getByRole("button", { name: "Save and approve ₹12,800" }).click();
  await expect(page.getByText("Price approved. The bid is ready to submit.")).toBeVisible();

  // The Submit step, then the record.
  await logIn(page, "executive");
  await page.goto("/submissions");
  await page.getByRole("tab", { name: /^Ready to submit/ }).click();
  await page.getByRole("link").filter({ hasText: number }).click();
  await expect(page.getByText("Papers, products and price are ready.")).toBeVisible();
  await expect(page.getByLabel("Not done")).toHaveCount(0);
  await expect(page.getByText("5116877-1234", { exact: false })).toBeVisible();
  await expect(page.getByText("Approved total, with GST: ₹12,800")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open GeM" })).toHaveAttribute("href", "https://gem.gov.in");
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await page.getByLabel("Submitted at (IST)").fill(istNow());
  await page.getByLabel("Reference on the acknowledgement").fill(`REF-${key}`);
  await page.getByLabel("Total price shown on GeM").fill("12,900");
  await page.getByRole("button", { name: "I submitted this bid on GeM" }).click();
  await expect(page.getByText("Write in the note why it is different.", { exact: false })).toBeVisible();
  await page.getByLabel("Total price shown on GeM").fill("12,800");
  await page.getByRole("button", { name: "I submitted this bid on GeM" }).click();
  await expect(page.getByText("The acknowledgement from GeM is not added yet.")).toBeVisible();
  await expect(page.getByText(`REF-${key}`)).toBeVisible();
  await page.getByLabel("Acknowledgement file").setInputFiles([{ name: "ack.pdf", mimeType: "application/pdf", buffer: pdf("Acknowledgement") }]);
  await expect(page.getByText("Acknowledgement: ack.pdf")).toBeVisible();
  await page.getByRole("button", { name: "Correct a mistake" }).click();
  await page.getByLabel("Reference on the acknowledgement").fill(`REF-${key}-A`);
  await page.getByLabel("Reason for the correction").fill("Typing mistake");
  await page.getByRole("button", { name: "Save correction" }).click();
  await expect(page.getByText(`REF-${key}-A`)).toBeVisible();

  // A question from the buyer is on the Home page until it is answered.
  await step(page, "Result");
  await page.getByRole("button", { name: "Add a question" }).click();
  await page.getByLabel("What the buyer asks").fill(`Send colour chart ${key}`);
  await page.getByLabel("Answer by (IST)").fill(istNow(30));
  await page.getByRole("button", { name: "Save question" }).click();
  await expect(page.getByText(`Send colour chart ${key}`)).toBeVisible();
  await page.goto("/");
  await page.getByRole("region", { name: "Upcoming deadlines" }).getByRole("link").filter({ hasText: number }).click();
  await page.getByRole("button", { name: "Mark as answered" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Mark as answered" }).click();
  await expect(page.getByText(/Answered on GeM, marked/)).toBeVisible();

  // Technical result, bidders and the final result.
  await page.getByLabel("We are qualified").check();
  await page.getByRole("button", { name: "Save technical result" }).click();
  await expect(page.getByText("Technical result recorded.")).toBeVisible();
  await page.getByRole("button", { name: "Enter bidders" }).click();
  await page.getByLabel("Bidder 1 name").fill("Rival Furniture");
  await page.getByLabel("Bidder 1 technical result").selectOption("yes");
  await page.getByLabel("Bidder 1 total price").fill("11,000");
  await page.getByRole("button", { name: "Add bidder" }).click();
  await page.getByLabel("Bidder 2 name").fill("Cheap Chairs");
  await page.getByLabel("Bidder 2 technical result").selectOption("no");
  await page.getByLabel("Bidder 2 total price").fill("9000");
  await page.getByRole("button", { name: "Fill ranks from prices" }).click();
  await expect(page.getByLabel("Our rank")).toHaveValue("2"); // the disqualified bidder does not count
  await page.setViewportSize(PHONE);
  await fits(page);
  await page.setViewportSize(DESK);
  await page.getByRole("button", { name: "Save bidders" }).click();
  await expect(page.getByText("16.4%")).toBeVisible();
  await page.getByLabel("We lost").check();
  await page.getByLabel("Reason", { exact: true }).selectOption("price");
  await page.getByRole("button", { name: "Save final result" }).click();
  await expect(page.getByText("Final result recorded.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Final result" }).getByText("Our price was higher", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "More actions" }).click();
  await expect(page.getByRole("menuitem", { name: "History" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "Correct the result" })).toHaveCount(0); // managers only
  await page.keyboard.press("Escape");

  // The result teaches the price history and the reports.
  await page.goto("/past-prices");
  await page.getByLabel("Search past prices").fill(chair);
  const row = page.getByRole("row").filter({ hasText: chair });
  await expect(row.getByText("₹1,180")).toBeVisible();
  await expect(row.getByText("Not known").first()).toBeVisible(); // with two items, nobody can tell the L1 rate of one
  await page.goto("/reports");
  await expect(page.getByRole("region", { name: "Why bids were lost" }).getByText("Our price was higher")).toBeVisible();
  for (const path of ["/", "/reports", "/submissions", `/bids/${id}?tab=submit`, `/bids/${id}?tab=result`]) {
    await page.setViewportSize(PHONE);
    await page.goto(path);
    await page.waitForTimeout(600);
    await fits(page);
  }
  await page.setViewportSize(DESK);

  // A manager can put a wrong result right, and the wrong one leaves the price history.
  await logIn(page, "manager");
  await page.goto(`/bids/${id}`);
  await choose(page, "More actions", "Correct the result");
  await page.getByRole("dialog").getByLabel("Reason").fill("Wrong bid");
  await page.getByRole("dialog").getByRole("button", { name: "Correct the result" }).click();
  await expect(page.getByRole("button", { name: "Save final result" })).toBeVisible();
  await page.getByLabel("We won").check();
  await page.getByRole("button", { name: "Save final result" }).click();
  await expect(page.getByText("We were L2. Write in the note", { exact: false })).toBeVisible();
  await page.getByLabel("Note (optional)").fill("Purchase preference, we matched L1");
  await page.getByLabel("Order value with GST").fill("11000");
  await page.getByRole("button", { name: "Save final result" }).click();
  await expect(page.getByText("Order value: ₹11,000")).toBeVisible();
  await step(page, "History");
  await expect(page.getByText(`reference REF-${key} → REF-${key}-A`, { exact: false })).toBeVisible();
  await expect(page.getByText("“Wrong bid”")).toBeVisible();
});
