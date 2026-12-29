import { expect, test, type Page } from "@playwright/test";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.
test.use({ actionTimeout: 10_000 });

async function logIn(page: Page, who: string) {
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}
/** Steps the other browser tests already click through are done with the same requests the pages send. */
async function send(page: Page, method: string, path: string, data?: unknown) {
  const r = await page.request.fetch(`/api${path}`, { method, data, headers: { "X-Requested-With": "gem-bids" } });
  expect(r.ok(), `${method} ${path}: ${await r.text()}`).toBeTruthy();
  return r.status() === 204 ? null : r.json();
}
const move = (page: Page, id: string, action: string, from_status: string) => send(page, "POST", `/bids/${id}/transition`, { action, from_status, reason: "Test" });
const istNow = (minutes = 0) => new Date(Date.now() + 5.5 * 3_600_000 + minutes * 60_000).toISOString().slice(0, 16);
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

test("from an uploaded PDF to a recorded submission and result", async ({ page }) => {
  test.setTimeout(180_000);
  const key = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/5${key}`;
  const chair = `Visitor Chair ${key}`;

  // Upload the bid PDF, find the tender and shortlist it.
  await logIn(page, "executive");
  await page.goto("/uploads");
  await page.locator('input[type="file"]').first().setInputFiles([{ name: `bid-${key}.pdf`, mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`, `Items: ${chair}`, "Bid end: 04-01-2030 15:00", `Line: ${chair} x 10`, "Spec: Colour = black", "Documents: ISO certificate") }]);
  await expect(page.getByText(number).first()).toBeVisible({ timeout: 45_000 });
  await page.getByRole("link", { name: number }).first().click();
  await expect(page).toHaveURL(/\/bids\/\d+/);
  const id = /bids\/(\d+)/.exec(page.url())![1];
  await page.getByRole("button", { name: "Shortlist" }).click();
  await expect(page.getByText("Bid is now: Shortlisted")).toBeVisible();
  await page.getByRole("tab", { name: /^Documents/ }).click();
  await expect(page.getByText(/^Read .* 1 page/).or(page.getByRole("button", { name: "Read with AI" }))).toBeVisible({ timeout: 45_000 });
  if (await page.getByRole("button", { name: "Read with AI" }).isVisible()) await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read .* 1 page/)).toBeVisible({ timeout: 45_000 });

  // Product, paper, package.
  await send(page, "POST", "/catalogue", { code: `V-${key}`, name: chair, gem_id: "5116877-1234", specs: [{ name: "Colour", value: "black" }] });
  await page.goto(`/bids/${id}?tab=catalogue`);
  await page.getByRole("button", { name: "Use the 1 item found in the PDF" }).click();
  await page.getByRole("button", { name: `Choose product for ${chair}` }).click();
  await page.getByRole("button", { name: `Compare ${chair}` }).click();
  await page.getByRole("button", { name: "Confirm this product" }).click();
  await page.getByRole("button", { name: "Catalogue match complete" }).click();
  await expect(page.getByText("The catalogue match is complete.", { exact: false })).toBeVisible();
  await page.goto(`/bids/${id}?tab=requirements`);
  await page.getByRole("listitem").filter({ hasText: "ISO certificate" }).first().getByRole("button", { name: /^Upload/ }).click();
  await page.getByLabel("Document file").setInputFiles([{ name: "iso.pdf", mimeType: "application/pdf", buffer: pdf("ISO") }]);
  await expect(page.getByRole("listitem").filter({ hasText: "ISO certificate" }).first().getByText("Available")).toBeVisible();
  await send(page, "POST", `/bids/${id}/packages`);
  await page.getByRole("tab", { name: "Submit", exact: true }).click();
  await expect(page.getByText("A submission is recorded once the bid is ready to submit.")).toBeVisible();

  // Go decision, rate, approval.
  await move(page, id, "request_decision", "SHORTLISTED");
  await logIn(page, "manager");
  await move(page, id, "approve_go", "GO_PENDING");
  const line = (await send(page, "GET", `/bids/${id}/lines`)).lines[0].id;
  const rates = await send(page, "POST", `/bids/${id}/rates`, { rates: [{ line_id: line, rate: "1180" }] });
  await move(page, id, "request_rate", "PREPARING");
  await send(page, "PUT", `/bids/${id}/costs`, { lines: [{ line_id: line, purchase: "777", floor_rate: "1000", ceiling_rate: "1500" }] });
  await send(page, "POST", `/bids/${id}/rates/${rates.versions[0].id}/approve`, {});

  // The final screen, then the record.
  await logIn(page, "executive");
  await page.goto("/submissions");
  await page.getByRole("tab", { name: /^Ready to submit/ }).click();
  await page.getByRole("link").filter({ hasText: number }).click();
  await expect(page.getByText("Submission package version 1 is up to date")).toBeVisible();
  await expect(page.getByLabel("Not done")).toHaveCount(0);
  await expect(page.getByText("5116877-1234", { exact: false })).toBeVisible();
  await expect(page.getByText("Approved total, with GST: ₹11,800")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open GeM" })).toHaveAttribute("href", "https://gem.gov.in");
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await page.getByLabel("Submitted at (IST)").fill(istNow());
  await page.getByLabel("Reference on the acknowledgement").fill(`REF-${key}`);
  await page.getByLabel("Total price shown on GeM").fill("11,900");
  await page.getByRole("button", { name: "I submitted this bid on GeM" }).click();
  await expect(page.getByText("Write in the note why it is different.", { exact: false })).toBeVisible();
  await page.getByLabel("Total price shown on GeM").fill("11,800");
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

  // A question from the buyer is on the dashboard until it is answered.
  await page.getByRole("button", { name: "Record the result" }).or(page.getByRole("tab", { name: "Results" })).first().click();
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
  await page.setViewportSize({ width: 390, height: 844 });
  await fits(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole("button", { name: "Save bidders" }).click();
  await expect(page.getByText("7.3%")).toBeVisible();
  await page.getByLabel("We lost").check();
  await page.getByLabel("Reason", { exact: true }).selectOption("price");
  await page.getByRole("button", { name: "Save final result" }).click();
  await expect(page.getByText("Final result recorded.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Final result" }).getByText("Our price was higher", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Correct the result" })).toHaveCount(0); // managers only

  // The result teaches the price history and the reports.
  await page.goto("/past-prices");
  await page.getByLabel("Search past prices").fill(chair);
  const row = page.getByRole("row").filter({ hasText: chair });
  await expect(row.getByText("₹1,180")).toBeVisible();
  await expect(row.getByText("₹1,100")).toBeVisible();
  await page.goto("/reports");
  await expect(page.getByRole("region", { name: "Why bids were lost" }).getByText("Our price was higher")).toBeVisible();
  for (const path of ["/", "/reports", "/submissions", `/bids/${id}?tab=submit`, `/bids/${id}?tab=results`]) {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(path);
    await page.waitForTimeout(600);
    await fits(page);
  }
  await page.setViewportSize({ width: 1280, height: 800 });

  // A manager can put a wrong result right, and the wrong one leaves the price history.
  await logIn(page, "manager");
  await page.goto(`/bids/${id}?tab=results`);
  await page.getByRole("button", { name: "Correct the result" }).click();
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
  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(page.getByText(`reference REF-${key} → REF-${key}-A`, { exact: false })).toBeVisible();
  await expect(page.getByText("“Wrong bid”")).toBeVisible();
});
