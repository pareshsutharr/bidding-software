import { expect, test } from "@playwright/test";
import { addBid, choose, fits, logIn, next, PHONE, section, send, step } from "./app";
import { pdf, scan } from "./pdf";

// The worker under test needs Tesseract, the program that reads scanned pages.

const file = (name: string, buffer: Buffer) => ({ name, mimeType: "application/pdf", buffer });

test("the app finds the expiry date of a paper, and a person presses it", async ({ page }) => {
  test.setTimeout(120_000);
  const id = String(Date.now()).slice(-8);
  await logIn(page, "executive");
  await page.goto("/documents");
  const scanned = await scan(page, [["CERTIFICATE OF REGISTRATION"], ["This certificate belongs to Example Furniture Company, Surat."], ["Date of issue", "23 February 2026"], ["Certificate Expiry Date", "22 February 2031"]]);
  await page.getByLabel("Choose papers").setInputFiles([
    file(`ISO certificate ${id}.pdf`, scanned),
    file(`Declaration A ${id}.pdf`, pdf("We declare that our company is not blacklisted by any buyer.")),
    file(`Declaration B ${id}.pdf`, pdf("We declare that we accept all the terms of this kind of bid.")),
    file(`Test report ${id}.pdf`, pdf("Test report of a sofa. The sample passed every test of the laboratory.")),
  ]);
  const paper = (name: string) => page.getByRole("listitem").filter({ hasText: `${name} ${id}` }).first();
  const iso = paper("ISO certificate");

  // Found by OCR and shown with its page and words. Nothing is entered yet.
  await expect(iso.getByText("Read by OCR, please check.")).toBeVisible({ timeout: 60_000 });
  await expect(iso.getByText(/Page 1 says “Certificate Expiry Date 22 February 2031”/)).toBeVisible();
  await expect(iso.getByText("Expiry not entered")).toBeVisible();
  await iso.getByRole("button", { name: `Use 22 Feb 2031 for ISO certificate ${id}` }).click();
  await expect(iso.getByText("Valid until 22 Feb 2031")).toBeVisible();
  await expect(iso.getByText("Not verified")).toHaveCount(0); // the button "Verify" stands there instead
  await expect(iso.getByRole("button", { name: `Verify ISO certificate ${id}` })).toBeVisible();

  // No date is printed in the others. One answer for all, and only for the kinds that a person leaves ticked.
  await expect(paper("Declaration A").getByText("No expiry date is printed in this paper.")).toBeVisible({ timeout: 60_000 });
  await expect(paper("Test report").getByText("No expiry date is printed in this paper.")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Answer for all" }).click();
  const list = page.getByRole("dialog");
  await expect(list.getByRole("checkbox", { name: `Declaration A ${id}` })).toBeChecked();
  await expect(list.getByRole("checkbox", { name: `Test report ${id}` })).not.toBeChecked();
  await list.getByRole("checkbox", { name: `Declaration B ${id}` }).uncheck();
  await list.getByRole("button", { name: /not expire$/ }).click();
  await expect(paper("Declaration A").getByText("Does not expire", { exact: true })).toBeVisible();
  for (const name of ["Declaration B", "Test report"]) await expect(paper(name).getByText("Expiry not entered")).toBeVisible();

  await page.setViewportSize(PHONE);
  await fits(page, "papers on a phone");
  page.on("dialog", (d) => d.accept());
  await page.setViewportSize({ width: 1280, height: 800 });
  for (const name of ["ISO certificate", "Declaration A", "Declaration B", "Test report"]) {
    await choose(page, `More for ${name} ${id}`, "Remove");
    await expect(paper(name)).toHaveCount(0);
  }
});

test("a scanned file of the buyer is read, and every value waits for a yes", async ({ page }) => {
  test.setTimeout(150_000);
  const id = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/6${id}`;
  await logIn(page, "executive");
  const scanned = await scan(page, [
    [`Bid Number: ${number}`], ["ANNEXURE A: TECHNICAL REQUIREMENTS"], ["Seat width", "450 mm minimum"], ["Frame material", "Teak wood"],
    ["EMD Amount", "18960"], ["Write to store.officer@police.gov.in for questions."],
  ]);

  // Without a bid the app asks for the number, and OCR has already seen it.
  await page.goto("/uploads");
  await page.getByLabel("Choose bid files").setInputFiles([file(`annexure ${id}.pdf`, scanned)]);
  const row = page.getByRole("listitem").filter({ hasText: `annexure ${id}` });
  const box = row.getByLabel(`Bid number for annexure ${id}.pdf`);
  await expect(row.getByText("The number below was read by OCR.")).toBeVisible({ timeout: 60_000 });
  await expect(box).toHaveValue(number);
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByText("Its pages were read by OCR. Open the bid and check them.")).toBeVisible();
  await expect(row.getByText("Read by OCR", { exact: true })).toBeVisible();
  await row.getByRole("link", { name: number }).click();

  // The words of the page, without the buyer's email address.
  const files = section(page, "Bid PDF");
  await files.getByText("1 scanned page read by OCR.").click();
  await expect(files.getByText(/Frame material\s+Teak wood/)).toBeVisible();
  await expect(files.getByText("[email address left out]")).toBeVisible();
  await expect(files.getByText("police.gov.in")).toHaveCount(0);

  // The deposit is shown, not used, until a person says so.
  const money = section(page, "Money terms");
  await expect(money.getByText("Read by OCR, please check. Not used until you say so.")).toBeVisible();
  await expect(section(page, "Bid information").getByText("₹18,960")).toHaveCount(0);
  await money.getByRole("button", { name: "Use the OCR value for EMD" }).click();
  await expect(section(page, "Bid information").getByText("₹18,960")).toBeVisible();

  // The specifications go on the item after a person has corrected them.
  const bid = /\/bids\/(\d+)/.exec(page.url())![1];
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(next(page).getByRole("button", { name: "Accept this bid" })).toHaveCount(0);
  await send(page, "POST", `/bids/${bid}/lines`, { title: "Sofa", quantity: "5" });
  await step(page, "Price");
  await page.reload();
  await page.getByRole("button", { name: "Check and add them" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Specifications")).toHaveValue("Seat width: 450 mm minimum\nFrame material: Teak wood");
  await dialog.getByLabel("Specifications").fill("Seat width: 450 mm minimum");
  await dialog.getByRole("button", { name: "These are right, add them" }).click();
  await expect(page.getByText("1 specification of the buyer")).toBeVisible();

  await page.setViewportSize(PHONE);
  for (const name of ["Price", "Check"]) {
    await step(page, name);
    await fits(page, name);
  }
});

test("typing a bid by hand still works without any file", async ({ page }) => {
  await logIn(page, "executive");
  await addBid(page, `GEM/2026/B/5${String(Date.now()).slice(-8)}`);
  await expect(page.getByText("Scanned pages are read by OCR on our own computer")).toBeVisible(); // the help text
  await expect(page.getByText(/\d+ scanned pages? read by OCR|Reading the scanned pages/)).toHaveCount(0);
});
