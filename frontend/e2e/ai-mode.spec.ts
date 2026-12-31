import { expect, test, type Page } from "@playwright/test";
import { addBid, fits, home, logIn, next, PHONE, section, send } from "./app";
import { pdf } from "./pdf";

// Run this one alone: AI mode is for the whole company. The app under test must run with LLM_PROVIDER=mock.

type Reader = { today: number; per_day: number; on: boolean };

/** A bid that the manager accepts, with a PDF. Nobody presses "Read with AI". */
async function accepted(page: Page, number: string) {
  const bid = await addBid(page, number);
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await page.getByLabel("The bid PDF").setInputFiles([{ name: "bid.pdf", mimeType: "application/pdf", buffer: pdf(`Bid Number: ${number}`, "Items: Sofa", "Documents: ISO certificate", "ATC: Two years warranty is needed.") }]);
  return bid;
}

test("with AI mode on, documents are read by themselves, and one that has to wait says why", async ({ page, browser }) => {
  test.setTimeout(240_000);
  const id = String(Date.now()).slice(-8);
  const office = await (await browser.newContext()).newPage(); // the admin, at another computer
  await logIn(office, "admin");
  const limits = async () => (await office.request.get("/api/reader")).json() as Promise<Reader>;
  await send(office, "PUT", "/reader", { on: false, per_day: 1000, usd_per_month: "20.00" });

  try {
    // One switch in Settings.
    await office.goto("/settings");
    const card = office.getByRole("link", { name: /^AI mode/ });
    await expect(card.getByText("Off", { exact: true })).toBeVisible();
    await card.click();
    await expect(office.getByText("AI mode is off.")).toBeVisible();
    await office.getByRole("switch", { name: "AI mode" }).click();
    await expect(office.getByRole("switch", { name: "AI mode" })).toHaveAttribute("aria-checked", "true");
    await expect(section(office, "Documents for AI").getByText("Nothing is waiting.").or(section(office, "Documents for AI").getByText("Not read").first())).toBeVisible({ timeout: 90_000 });

    // From here on it is enough to accept a bid.
    await logIn(page, "manager");
    await accepted(page, `GEM/2026/B/5${id}`);
    await expect(page.getByText(/^Read by AI .* 1 page/)).toBeVisible({ timeout: 45_000 });
    await expect(page.getByText("Two years warranty is needed.")).toBeVisible();

    // The limit is used up. The document waits, and says why and until when.
    const { today } = await limits();
    await office.getByLabel("Most readings in a day").fill(String(today));
    await office.getByRole("button", { name: "Save limits" }).click();
    await expect(office.getByText("Limits saved.")).toBeVisible();
    const waits = `GEM/2026/B/6${id}`;
    const bid = await accepted(page, waits);
    await expect(page.getByText(`Waiting for AI. Today's limit of ${today} AI readings is used up. It starts again by itself at midnight, or when an admin raises the limit.`)).toBeVisible();
    await expect(next(page).getByRole("heading", { name: "The bid PDF waits for AI" })).toBeVisible();
    // What needs no AI does not wait with it.
    await page.goto("/uploads");
    await page.getByLabel("Choose bid files").setInputFiles([{ name: `broken-${id}.pdf`, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 broken") }]);
    const broken = page.getByRole("listitem").filter({ hasText: `broken-${id}.pdf` });
    await expect(broken.getByText("could not be opened")).toBeVisible({ timeout: 6_000 });
    await broken.getByRole("button", { name: "Dismiss" }).click();
    await expect(broken.getByText("Dismissed")).toBeVisible();
    await page.goto("/");
    const line = page.getByRole("region", { name: "Waiting documents" });
    await expect(line.getByText("1 document is waiting to be read")).toBeVisible();
    await expect(line.getByText(`Today's limit of ${today} AI readings is used up.`)).toBeVisible();
    await expect(line.getByRole("link")).toHaveCount(0); // only an admin can change it
    await page.setViewportSize(PHONE);
    await fits(page, "home");
    const row = section(office, "Documents for AI").getByRole("listitem").filter({ hasText: waits });
    await office.reload();
    await expect(row.getByText("Waiting", { exact: true })).toBeVisible();
    await office.setViewportSize(PHONE);
    await fits(office, "AI mode");

    // The admin raises the limit, and nobody has to do anything at the document.
    await page.goto(`/bids/${bid}`);
    await office.getByLabel("Most readings in a day").fill("1000");
    await office.getByRole("button", { name: "Save limits" }).click();
    await expect(page.getByText(/^Read by AI .* 1 page/)).toBeVisible({ timeout: 90_000 });
    await expect(row).toHaveCount(0);
    await page.goto("/");
    await expect(home(page)).toBeVisible();
    await expect(line).toHaveCount(0);
  } finally {
    await send(office, "PUT", "/reader", { on: false, per_day: 1000, usd_per_month: "20.00" }); // the other suites read more than 50 a day
  }
  await office.reload();
  await expect(office.getByText("AI mode is off.")).toBeVisible();
});
