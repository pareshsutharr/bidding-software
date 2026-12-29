import { expect, test, type Page } from "@playwright/test";
import { pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing.

async function logIn(page: Page, who: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

test("read a bid PDF, settle every document, write the letter and make the package", async ({ page }) => {
  test.setTimeout(150_000);
  const id = String(Date.now()).slice(-8);
  const number = `GEM/2026/B/3${id}`;
  const iso = `ISO 9001 certificate ${id}`;
  const file = (name: string, ...lines: string[]) => ({ name, mimeType: "application/pdf", buffer: pdf(...lines) });
  page.on("dialog", (d) => d.accept());

  // The letterhead is set once, by an admin.
  await logIn(page, "admin");
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Letterhead" }).click();
  await page.getByLabel("Company name").fill("Example Furniture Company");
  await page.getByLabel("Address").fill("12 Market Road, Surat");
  await page.getByRole("button", { name: "Save letterhead" }).click();
  await expect(page.getByText("Letterhead saved.")).toBeVisible();
  await page.getByRole("tab", { name: "AI reader" }).click();
  await expect(page.getByText("Test reader is on.")).toBeVisible();
  await page.getByRole("button", { name: "Demo Admin" }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/login/);

  // The library: add, enter the expiry date, verify.
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByLabel("Choose documents").setInputFiles([file(`${iso}.pdf`, "ISO"), { name: "notes.pdf", mimeType: "application/pdf", buffer: Buffer.from("not a pdf") }]);
  await expect(page.getByText(/notes.pdf: /)).toBeVisible();
  const card = page.getByRole("listitem").filter({ hasText: iso }).first();
  await expect(card.getByText("Expiry not entered")).toBeVisible();
  await card.getByRole("button", { name: `Verify ${iso}` }).click();
  await page.getByLabel("Expiry date").fill("2031-03-31");
  await page.getByRole("button", { name: "Save and verify" }).click();
  await expect(card.getByText("Valid until 31 Mar 2031")).toBeVisible();
  await expect(card.getByText("Verified", { exact: true })).toBeVisible();

  // The tender and its PDF.
  await page.goto("/inbox");
  await page.getByRole("button", { name: "Add tender" }).click();
  await page.getByRole("dialog").getByLabel("Bid number").fill(number);
  await page.getByRole("dialog").getByRole("button", { name: "Add tender" }).click();
  await page.getByRole("button", { name: "Shortlist" }).click();
  await expect(page.getByText("Bid is now: Shortlisted")).toBeVisible();
  await page.getByRole("tab", { name: /^Documents/ }).click();
  await page.getByLabel("Add a PDF to this tender").setInputFiles([file("bid.pdf", `Bid Number: ${number}`, "Items: Sofa", "Organisation: Test Police Office", "EMD amount: 18,960", "Bid end: 04-01-2030 15:00", "Sample required: No", "Documents: ISO certificate, Bidder Turnover", "ATC: Two years warranty is needed.")]);
  await page.getByRole("button", { name: "Read with AI" }).click();
  await expect(page.getByText(/^Read .* 1 page/)).toBeVisible({ timeout: 45_000 });
  await expect(page.getByRole("heading", { name: "Sofa", exact: true })).toBeVisible();

  // Details show the page and the words; a person can correct them.
  await page.getByRole("tab", { name: "Details" }).click();
  await expect(page.getByText("“EMD amount: 18,960”")).toBeVisible();
  await expect(page.getByText("Two years warranty is needed.")).toBeVisible();
  await page.getByRole("button", { name: "Correct Sample required" }).click();
  await page.getByRole("dialog").getByLabel("Value").selectOption("yes");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("These differ. The first value is used.")).toBeVisible();

  // Requirements: confirm the suggestion, upload one, skip none.
  await page.getByRole("tab", { name: /^Requirements/ }).click();
  const need = (name: string) => page.getByRole("region", { name: "Documents the buyer asks for" }).getByRole("listitem").filter({ hasText: name }).first();
  await expect(need("ISO certificate").getByText("Check and confirm")).toBeVisible();
  await need("ISO certificate").getByRole("button", { name: "Yes, use this" }).click();
  await expect(need("ISO certificate").getByText("Available")).toBeVisible();

  await page.getByRole("button", { name: "Write letter" }).click();
  await expect(page.getByLabel("Text")).toHaveValue(/1\. Two years warranty is needed\./);
  await page.getByRole("button", { name: "Save letter" }).click();
  await expect(need("Signed letter").getByText("Missing")).toBeVisible();
  const letter = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download letter (PDF)" }).click();
  expect((await letter).suggestedFilename()).toContain("ATC letter.pdf");

  await page.getByRole("tab", { name: "Submission Package" }).click();
  await expect(page.getByText("Settle these on the Requirements tab first:")).toBeVisible();
  await expect(page.getByRole("button", { name: "Make the package" })).toBeDisabled();

  // The same open items are on the Missing Documents page.
  const bidUrl = page.url().split("?")[0];
  await page.getByRole("link", { name: /^Missing Documents/ }).click();
  const group = page.getByRole("region", { name: number });
  await expect(group.getByText("Bidder Turnover")).toBeVisible();
  await expect(group.getByText("ISO certificate", { exact: true })).toHaveCount(0);

  await page.goto(`${bidUrl}?tab=requirements`);
  await need("Bidder Turnover").getByRole("button", { name: "Not needed" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Exempt as MSE");
  await page.getByRole("dialog").getByRole("button", { name: "Mark as not needed" }).click();
  await expect(need("Bidder Turnover").getByText("Exempt as MSE")).toBeVisible();
  await need("Signed letter").getByRole("button", { name: "Upload" }).click();
  await page.getByLabel("Document file").setInputFiles([file("signed letter.pdf", "Signed")]);
  await expect(need("Signed letter").getByText("Available")).toBeVisible();

  await need("Signed letter").getByRole("button", { name: "Details of signed letter" }).click();
  await page.getByRole("button", { name: "Save and verify" }).click();
  await expect(page.getByText("Saved and verified.").first()).toBeVisible();
  await expect(need("Signed letter").getByText("Not verified")).toHaveCount(0);

  await page.getByRole("tab", { name: "Submission Package" }).click();
  await page.getByRole("button", { name: "Make the package" }).click();
  await expect(page.getByText("Up to date")).toBeVisible();
  await expect(page.getByRole("button", { name: "Make a new version" })).toBeDisabled();
  const zip = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download all (ZIP)" }).click();
  expect((await zip).suggestedFilename()).toContain("package v1.zip");

  // Replacing a used document makes the package out of date and asks for a new check.
  await page.goto("/documents");
  await page.getByLabel(`New version of ${iso}`).setInputFiles([file("iso-new.pdf", "ISO new")]);
  await expect(card.getByText("Version 2")).toBeVisible();
  await page.goto("/packages");
  await expect(page.getByRole("listitem").filter({ hasText: number }).getByText("Out of date: make a new version")).toBeVisible();
  await page.goto(`${bidUrl}?tab=requirements`);
  await expect(need("ISO certificate").getByText("Check and confirm")).toBeVisible();

  await page.goto("/documents");
  await card.getByRole("button", { name: `Remove ${iso}` }).click();
  await expect(card).toHaveCount(0);
});

test("reports open and the CSV downloads", async ({ page }) => {
  await logIn(page, "manager");
  await page.getByRole("link", { name: "Reports" }).click();
  await page.getByLabel("Period").selectOption("all");
  await expect(page.getByRole("region", { name: "Workload" })).toBeVisible();
  const csv = page.waitForEvent("download");
  await page.getByRole("link", { name: "My tenders (CSV)" }).click();
  expect((await csv).suggestedFilename()).toBe("tenders.csv");
});

test("document pages and every tender tab fit a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await logIn(page, "manager");
  const fits = async (what: string) => {
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), what).toBeLessThanOrEqual(0);
  };
  for (const [path, name] of [["/documents", "Documents"], ["/requirements", "Document Requirements"], ["/missing-documents", "Missing Documents"], ["/packages", "Submission Packages"], ["/reports", "Reports"]]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
    await fits(path);
  }
  await page.goto("/packages");
  await page.getByRole("listitem").getByRole("link").first().click();
  await expect(page).toHaveURL(/tab=package/);
  const bidUrl = page.url().split("?")[0];
  for (const tab of ["details", "documents", "requirements", "package"]) {
    await page.goto(`${bidUrl}?tab=${tab}`);
    await expect(page.getByRole("tabpanel")).toBeVisible();
    await fits(tab);
  }
});
