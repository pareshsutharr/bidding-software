import { expect, test } from "@playwright/test";
import { addBid, choose, fits, logIn, next, PHONE, section, step } from "./app";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.

test("read a bid PDF, settle every paper, and the app puts the PDFs together by itself", async ({ page }) => {
  test.setTimeout(180_000);
  const id = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/3${id}`;
  const iso = `ISO 9001 certificate ${id}`;
  const file = (name: string, ...lines: string[]) => ({ name, mimeType: "application/pdf", buffer: pdf(...lines) });
  page.on("dialog", (d) => d.accept());

  // The letterhead is set once, by an admin.
  await logIn(page, "admin");
  await page.goto("/settings?tab=letterhead");
  await page.getByLabel("Company name").fill("Example Furniture Company");
  await page.getByLabel("Address").fill("12 Market Road, Surat");
  await page.getByRole("button", { name: "Save letterhead" }).click();
  await expect(page.getByText("Letterhead saved.")).toBeVisible();
  await page.goto("/settings?tab=reader");
  await expect(page.getByText("Test reader is on.")).toBeVisible();

  // Our papers: add one, say until when it is valid, verify it.
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByLabel("Choose papers").setInputFiles([file(`${iso}.pdf`, "ISO"), { name: "notes.pdf", mimeType: "application/pdf", buffer: Buffer.from("not a pdf") }]);
  await expect(page.getByText(/notes.pdf: /)).toBeVisible();
  const paper = page.getByRole("listitem").filter({ hasText: iso }).first();
  await expect(paper.getByText("Expiry not entered")).toBeVisible();
  await expect(paper.getByRole("button", { name: `Verify ${iso}` })).toHaveCount(0); // the date comes first
  await paper.getByLabel("Valid until").fill("2031-03-31");
  await paper.getByRole("button", { name: "Save" }).click();
  await expect(paper.getByText("Valid until 31 Mar 2031")).toBeVisible();
  await paper.getByRole("button", { name: `Verify ${iso}` }).click();
  await expect(paper.getByText("Verified", { exact: true })).toBeVisible();

  // The bid and its PDF. The next step always says what to do.
  const bid = await addBid(page, number);
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(next(page).getByRole("heading", { name: "Add the bid PDF" })).toBeVisible();
  await page.getByLabel("The bid PDF").setInputFiles([file("bid.pdf", `Bid Number: ${number}`, "Items: Sofa", "Organisation: Test Police Office", "EMD amount: 18,960", "Bid end: 04-01-2030 15:00", "Sample required: No", "Documents: ISO certificate, Bidder Turnover", "ATC: Two years warranty is needed.")]);
  await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read by AI .* 1 page/)).toBeVisible({ timeout: 45_000 });
  await expect(page.getByRole("heading", { name: "Sofa", exact: true })).toBeVisible();

  // Every value shows its page and its words, and a person can correct it.
  await expect(page.getByText("“EMD amount: 18,960”")).toBeVisible();
  await expect(page.getByText("Two years warranty is needed.")).toBeVisible();
  await page.getByText("More from the bid PDF").click();
  await page.getByRole("button", { name: "Correct Sample required" }).click();
  await page.getByRole("dialog").getByLabel("Value").selectOption("yes");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("These differ. The first value is used.")).toBeVisible();

  // Papers: the app found one of ours. A person looks at it and says yes.
  await step(page, "Papers");
  const [found, missing, ready] = ["Papers to check", "Missing papers", "Ready papers"].map((name) => section(page, name));
  const line = (where: typeof found, name: string) => where.getByRole("listitem").filter({ hasText: name });
  await expect(line(found, "ISO certificate").getByText(iso)).toBeVisible();
  await page.getByLabel("Use the paper for ISO certificate").check();
  await found.getByRole("button", { name: "Use the ticked paper" }).click();
  await expect(line(ready, "ISO certificate").getByText("Ready", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Read the draft" }).click();
  await expect(page.getByLabel("Text")).toHaveValue(/1\. Two years warranty is needed\./);
  await page.getByRole("button", { name: "Save letter" }).click();
  await expect(line(missing, "Signed letter")).toBeVisible();
  const letter = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download letter (PDF)" }).click();
  expect((await letter).suggestedFilename()).toContain("ATC letter.pdf");
  await expect(page.getByText("Not yet: 2 papers are still open.")).toBeVisible();

  // The same open papers are on one page for all bids.
  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByRole("link", { name: /^Missing papers/ }).click();
  const group = page.getByRole("region", { name: number });
  // The nearest deadline comes first, 25 bids on a page, and other tests leave bids behind.
  await expect(async () => {
    const more = page.getByRole("navigation", { name: "Pages" }).getByRole("button", { name: "Next" });
    if (!(await group.isVisible()) && (await more.isVisible()) && (await more.isEnabled())) await more.click();
    await expect(group.getByText("Bidder Turnover")).toBeVisible({ timeout: 1500 });
  }).toPass({ timeout: 30_000 });
  await expect(group.getByText("ISO certificate", { exact: true })).toHaveCount(0);

  await page.goto(`/bids/${bid}?tab=papers`);
  await choose(page, "More for Bidder Turnover", "Not needed");
  await page.getByRole("dialog").getByLabel("Reason").fill("Exempt as MSE");
  await page.getByRole("dialog").getByRole("button", { name: "Mark as not needed" }).click();
  await expect(line(ready, "Bidder Turnover").getByText("Exempt as MSE")).toBeVisible();
  await line(missing, "Signed letter").getByRole("button", { name: "Upload" }).click();
  await page.getByLabel("Document file").setInputFiles([file("signed letter.pdf", "Signed")]);
  await expect(line(ready, "Signed letter").getByText("Not verified")).toBeVisible();
  await line(ready, "Signed letter").getByRole("button", { name: /^Details of / }).click();
  await page.getByRole("button", { name: "Save and verify" }).click();
  await expect(page.getByText("Saved and verified.").first()).toBeVisible();
  await expect(line(ready, "Signed letter").getByText("Not verified")).toHaveCount(0);

  // That was the last one. Nobody presses anything, and the PDFs for GeM appear on the open page.
  const finished = section(page, "Submission package");
  await expect(finished.getByText("Version 1", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(finished.getByText("Up to date")).toBeVisible();
  const zip = page.waitForEvent("download");
  await finished.getByRole("link", { name: "Download all (ZIP)" }).click();
  expect((await zip).suggestedFilename()).toContain("package v1.zip");

  // A new copy of a paper must be looked at again, and the PDFs are out of date.
  await page.goto("/documents");
  await page.getByLabel(`New copy of ${iso}`).setInputFiles([file("iso-new.pdf", "ISO new")]);
  await expect(paper.getByText(/copy 2/)).toBeVisible();
  await page.goto(`/bids/${bid}`);
  await expect(next(page).getByRole("heading", { name: "Check 1 paper we found for you" })).toBeVisible();
  await next(page).getByRole("button", { name: "Check the papers" }).click();
  await expect(line(found, "ISO certificate")).toBeVisible();
  await expect(finished.getByText("Out of date")).toBeVisible();

  await page.goto("/documents");
  await choose(page, `More for ${iso}`, "Remove");
  await expect(paper).toHaveCount(0);
});

test("reports open and the CSV downloads", async ({ page }) => {
  await logIn(page, "manager");
  await page.getByRole("link", { name: "Reports" }).click();
  await page.getByLabel("Period").selectOption("all");
  await expect(page.getByRole("region", { name: "Workload" })).toBeVisible();
  const csv = page.waitForEvent("download");
  await page.getByRole("link", { name: "My bids (CSV)" }).click();
  expect((await csv).suggestedFilename()).toBe("tenders.csv");
});

test("the pages for papers and every step of a bid fit a phone", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await logIn(page, "manager");
  for (const [path, name] of [["/documents", "Our papers"], ["/missing-documents", "Missing papers"], ["/reports", "Reports"]]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name, exact: true, level: 1 })).toBeVisible();
    await fits(page, path);
  }
  await page.goto("/missing-documents");
  await page.locator("main section header").getByRole("link").first().click();
  await expect(page).toHaveURL(/tab=requirements/);
  for (const name of ["Papers", "Price", "Submit", "Result", "History", "Check"]) {
    await step(page, name);
    await expect(page.getByRole("tabpanel")).toHaveCount(1);
    await fits(page, name);
  }
});
