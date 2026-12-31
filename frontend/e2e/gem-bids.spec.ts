import { expect, test, type Page } from "@playwright/test";
import { existsSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fits, HEADERS, logIn as login, next, PHONE, section, step } from "./app";
import { gemPdf, pdf } from "./pdf";

// The app under test must run with LLM_PROVIDER=mock: an invented reader that costs nothing. GeM itself is never opened.
/** The page for files. Each file has its own row there, the newest first. */
async function openUploads(page: Page) {
  await login(page, "executive");
  await page.goto("/uploads");
  const row = (name: string) => page.getByRole("list", { name: "Recent uploads" }).getByRole("listitem").filter({ hasText: name });
  return { choose: page.getByLabel("Choose bid files"), row };
}
const file = (name: string, ...lines: string[]) => ({ name, mimeType: "application/pdf", buffer: pdf(...lines) });
/** What a person downloads from GeM: rows with borders, items, consignees and the buyer's terms. */
const fromGem = (name: string, number: string, id: string) => ({
  name,
  mimeType: "application/pdf",
  buffer: gemPdf([
    `Bid Number: ${number}`,
    "Dated: 23-12-2029",
    ["Bid End Date/Time", "04-01-2030 15:00:00"],
    ["Bid Offer Validity (From End Date)", "180 (Days)"],
    ["Ministry/State Name", "Ministry Of Testing"],
    ["Total Quantity", "25"],
    ["Item Category", `Steel chair ${id} (Q2)`],
    ["Document required from seller", "Experience Criteria,OEM Authorization Certificate"],
    ["RA Qualification Rule", "H1-Highest Priced Bid Elimination"],
    ["EMD Amount", "18960"],
    `Steel chair ${id} ( 25 pieces )`,
    "Technical Specifications",
    ["Specification Name", "Bid Requirement (Allowed Values)"],
    ["Seat width", "450 mm"],
    ["Seat material", "Mesh"],
    "Consignees/Reporting Officer and Quantity",
    ["S.No.", "Consignee Reporting/Officer", "Address", "Quantity", "Delivery Days"],
    ["1", "A Tester", "462022,Test Store", "25", "45"],
    "Buyer Added Bid Specific Terms and Conditions",
    "1. Generic",
    "OPTION CLAUSE: The Purchaser may change the quantity by 25 percent.",
    "Disclaimer",
  ]),
});

test("PDFs downloaded from GeM become full bids", async ({ page }) => {
  test.setTimeout(120_000); // the app removes a PDF up to half a minute after it was read
  const id = String(Date.now()).slice(-8);
  const { choose, row } = await openUploads(page);
  await choose.setInputFiles([fromGem(`one-${id}.pdf`, `GEM/2026/B/5${id}`, id), file(`scan-${id}.pdf`, `no number ${id}`), { name: "notes.pdf", mimeType: "application/pdf", buffer: Buffer.from("not a pdf") }]);
  await expect(page.getByText(/notes.pdf: /)).toBeVisible();
  const [one, scan] = [row(`one-${id}.pdf`), row(`scan-${id}.pdf`)];
  await expect(one.getByText("Read", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(one.getByText(/^1 page: \d+ details, 1 item, 2 (papers|documents) to give, 1 term$/)).toBeVisible();
  await scan.getByLabel(`Bid number for scan-${id}.pdf`).fill(`GEM/2026/B/6${id}`);
  await scan.getByRole("button", { name: "Save" }).click();
  await expect(scan.getByText("Filed, not read")).toBeVisible({ timeout: 30_000 });
  await expect(scan.getByText(/usual bid layout/)).toBeVisible();

  await page.goto(`/bids?closing=all&q=${id}`);
  await page.getByRole("link", { name: `Steel chair ${id}`, exact: true }).click();
  await expect(page.getByText("04 Jan 2030, 15:00 IST").first()).toBeVisible();
  await expect(page.getByText("₹18,960").first()).toBeVisible();

  await expect(page.getByText(/OPTION CLAUSE: The Purchaser may change/)).toBeVisible();
  await expect(page.getByText("Madhya Pradesh").first()).toBeVisible();
  const more = page.getByText("More from the bid PDF");
  await more.click();
  const items = section(page, "Items (BOQ)");
  await items.getByText("2 specifications").click();
  await expect(items.getByText("450 mm")).toBeVisible();
  await expect(items.getByText("A Tester, 462022,Test Store")).toBeVisible();
  await expect(section(page, "Everything else in the PDF").getByText("H1-Highest Priced Bid Elimination")).toBeVisible();
  const bidPdf = section(page, "Bid PDF");
  await expect(bidPdf.getByText(/^Read in full .* 1 page:/)).toBeVisible();
  await step(page, "Papers");
  await expect(page.getByText("OEM Authorization Certificate").first()).toBeVisible();

  // Nothing in it needs a person, so the PDF goes. What was read stays, and the PDF can be brought back.
  await expect(async () => {
    await page.reload();
    await step(page, "Check");
    await expect(bidPdf.getByText(/read, then removed/)).toBeVisible({ timeout: 3000 });
  }).toPass({ timeout: 60_000 });
  await expect(bidPdf.getByRole("button", { name: "Open", exact: true })).toHaveCount(0);
  await expect(page.getByText(/^Bid PDF, page 1$/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "page 1", exact: true })).toHaveCount(0);
  await step(page, "Papers");
  await expect(page.getByText(/bid PDF, page 1/).first()).toBeVisible();
  await step(page, "Check");
  await page.getByLabel("Add a PDF to this bid").setInputFiles(fromGem("again.pdf", `GEM/2026/B/5${id}`, id));
  await expect(bidPdf.getByRole("button", { name: "Open", exact: true })).toBeVisible();
  await expect(bidPdf.getByText(/original kept/)).toBeVisible();

  // After "Accept" the items of the PDF are listed without another press.
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await step(page, "Price");
  await expect(section(page, "Items").getByText(`Steel chair ${id}`).first()).toBeVisible();
  await expect(page.getByLabel(/^Quantity/)).toHaveValue("25");
});

test("AI reads an uploaded PDF only when it is asked for", async ({ page }) => {
  await page.setViewportSize(PHONE);
  const id = String(Date.now()).slice(-8);
  const { choose, row } = await openUploads(page);
  const ai = page.getByLabel(/Also read each PDF with AI/);
  await expect(ai).not.toBeChecked();
  await choose.setInputFiles(file(`plain-${id}.pdf`, `Bid Number: GEM/2026/B/7${id}`, "Items: Not to be read"));
  await expect(row(`plain-${id}.pdf`).getByText("Filed, not read")).toBeVisible({ timeout: 30_000 });
  await ai.check();
  await choose.setInputFiles(file(`old-${id}.pdf`, `Bid Number: GEM/2026/B/8${id}`, `Items: Old scan ${id}`));
  await expect(row(`old-${id}.pdf`).getByText("Read", { exact: true })).toBeVisible({ timeout: 30_000 });
  await fits(page);
  await row(`plain-${id}.pdf`).getByRole("link", { name: `GEM/2026/B/7${id}` }).click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText("Not to be read")).toHaveCount(0);
});

// Start the api and the worker with APIFY_TOKEN=e2e and APIFY_URL set to `python -m tests.fake_apify`, which costs nothing.
const FETCH = process.env.E2E_APIFY;

/** Leaves only these keywords active, and room in the limits. Gives back a way to put the others on again. */
async function onlyKeywords(page: Page, ...texts: string[]) {
  await login(page, "admin");
  const limits = await page.request.put("/api/gem/settings", { headers: HEADERS, data: { enabled: true, daily_limit_usd: "50", monthly_limit_usd: "500" } });
  expect(limits.ok()).toBe(true);
  await page.context().clearCookies();
  await login(page, "manager");
  type Keyword = { id: number; text: string; category: string | null; match: string; exclude: string[]; enabled: boolean };
  const all: Keyword[] = (await (await page.request.get("/api/keywords")).json()).items.filter((k: Keyword) => k.enabled);
  const set = async (k: Keyword, enabled: boolean) => {
    const { id, text, category, match, exclude } = k;
    expect((await page.request.put(`/api/keywords/${id}`, { headers: HEADERS, data: { text, category, match, exclude, enabled } })).ok()).toBe(true);
  };
  for (const k of all) await set(k, false);
  const mine: number[] = [];
  for (const text of texts) mine.push((await (await page.request.post("/api/keywords", { headers: HEADERS, data: { text } })).json()).id);
  return async () => {
    for (const id of mine) await page.request.delete(`/api/keywords/${id}`, { headers: HEADERS });
    for (const k of all) await set(k, true);
  };
}

test("one button fetches the bids of every active keyword", async ({ page }) => {
  test.skip(!FETCH, "E2E_APIFY is not set");
  test.setTimeout(150_000); // the worker may be busy with other jobs first
  const id = String(Date.now()).slice(-8);
  const restore = await onlyKeywords(page, `Sofa ${id}`, `Towel ${id}`);
  try {
    await page.goto("/");
    await page.getByRole("button", { name: "Fetch bids" }).click();
    const dialog = page.getByRole("dialog", { name: "Fetch bids from GeM" });
    await expect(dialog.getByText("active keywords (2)")).toBeVisible();
    await expect(dialog.getByRole("button")).toHaveCount(3); // Cancel, Start fetching, and the x of every window
    await dialog.getByRole("button", { name: "Start fetching" }).click();
    await expect(dialog.getByText(`“Sofa ${id}”, keyword 1 of 2`)).toBeVisible();
    await dialog.getByRole("button", { name: "Close window" }).click();
    await expect(page.getByRole("button", { name: "Fetching bids…" })).toBeVisible();
    await page.getByRole("link", { name: /^Find bids/ }).first().click(); // it fills by itself, without a reload
    // Bids of keywords that were just switched off can still be in the list for a moment.
    await expect(page.getByText("Bids are being fetched from GeM.", { exact: false }).or(page.getByRole("button", { name: /^Accept / }).first())).toBeVisible();
    await expect(page.getByRole("link", { name: `Sofa ${id} model 1`, exact: true })).toBeVisible({ timeout: 45_000 });
    await expect(page.getByRole("link", { name: `Towel ${id} model 3`, exact: true })).toBeVisible({ timeout: 45_000 });
    await page.getByRole("button", { name: "Fetch bids" }).click();
    await expect(dialog.getByText(/^Finished, /)).toBeVisible({ timeout: 45_000 });
    await expect(dialog.getByText(/^6 new bids, 0 already here\./)).toBeVisible();
    await dialog.getByRole("button", { name: "Start fetching" }).click();
    await expect(dialog.getByText(/fetched minutes ago/)).toBeVisible();
    await page.goto(`/bids?closing=all&q=${id}`);
    await page.getByRole("link", { name: `Sofa ${id} model 1`, exact: true }).click();
    await expect(page.getByText("₹18,960").first()).toBeVisible();
    await step(page, "Papers"); // the list of papers is there without a PDF
    await expect(page.getByText("Turnover certificate · from GeM, by Fetch bids")).toBeVisible();
    // So are the items, as soon as somebody wants the bid. The page says that the specifications are on GeM.
    await next(page).getByRole("button", { name: "Accept this bid" }).click();
    await expect(next(page).getByRole("button", { name: "Accept this bid" })).toHaveCount(0);
    await step(page, "Price");
    await expect(section(page, "Items").getByText(`1. Sofa ${id}`)).toBeVisible();
    await expect(section(page, "Items").getByLabel("Quantity (pieces)")).toHaveValue("10");
    await expect(page.getByRole("link", { name: "Open the bid PDF on GeM" })).toHaveAttribute("href", /^https:\/\/bidplus\.gem\.gov\.in\//);
  } finally {
    await restore();
  }
});

test("fetching can be stopped, and says so when GeM refuses", async ({ page }) => {
  test.skip(!FETCH, "E2E_APIFY is not set");
  test.setTimeout(90_000);
  await page.setViewportSize(PHONE);
  const id = String(Date.now()).slice(-8);
  const restore = await onlyKeywords(page, `slow ${id}`);
  let again = async () => {};
  try {
    await page.goto("/");
    await page.getByRole("button", { name: "Fetch bids" }).click();
    const dialog = page.getByRole("dialog", { name: "Fetch bids from GeM" });
    await dialog.getByRole("button", { name: "Start fetching" }).click();
    await expect(dialog.getByText(/^[1-9] new bids?, /)).toBeVisible({ timeout: 45_000 });
    const box = await dialog.boundingBox();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    await dialog.getByRole("button", { name: "Stop" }).click();
    await expect(dialog.getByText("Someone pressed Stop.")).toBeVisible({ timeout: 30_000 });

    again = await onlyKeywords(page, `blocked ${id}`);
    await page.goto("/");
    await page.getByRole("button", { name: "Fetch bids" }).click();
    await dialog.getByRole("button", { name: "Start fetching" }).click();
    await expect(dialog.getByText("GeM did not let Apify in. Try again later.")).toBeVisible({ timeout: 30_000 });
    await expect(dialog.getByRole("button", { name: "Start fetching" })).toBeEnabled();

    await page.context().clearCookies();
    await login(page, "admin");
    await page.goto("/settings?tab=sources");
    const runs = page.getByRole("list", { name: "Last runs" });
    await expect(runs.getByText("Failed: GeM did not let Apify in. Try again later.").first()).toBeVisible();
    await page.getByLabel("Most in a day (US$)").fill("49.50");
    await page.getByRole("button", { name: "Save limits" }).click();
    await expect(page.getByText("Saved.")).toBeVisible();
    await page.reload();
    await expect(page.getByLabel("Most in a day (US$)")).toHaveValue("49.50");
    await fits(page);
    await page.context().clearCookies();
    await login(page, "manager");
  } finally {
    await again();
    await restore();
  }
});

// Start the api and the worker with DOWNLOADS_PATH set to an empty folder, and give the same folder here.
const DOWNLOADS = process.env.E2E_DOWNLOADS;

test("a PDF from the Downloads folder comes in by itself while the switch is on", async ({ page }) => {
  test.skip(!DOWNLOADS, "E2E_DOWNLOADS is not set");
  test.setTimeout(120_000);
  const id = String(Date.now()).slice(-7);
  const [before, after] = [`8${id}`, `9${id}`].map((n) => ({ number: `GEM/2026/B/${n}`, file: join(DOWNLOADS!, `GeM-Bidding-${n}.pdf`) }));
  writeFileSync(before.file, fromGem("", before.number, `old ${id}`).buffer); // downloaded before it was turned on
  await login(page, "executive");
  await page.request.put("/api/gem-downloads", { headers: HEADERS, data: { enabled: false } });
  const { row } = await openUploads(page);
  const watch = page.getByRole("switch", { name: "Watch the Downloads folder" });
  await expect(watch).not.toBeChecked();
  await watch.click();
  await expect(watch).toBeChecked();
  await expect(row(before.number).getByText("Read", { exact: true })).toBeVisible({ timeout: 50_000 });
  writeFileSync(after.file, fromGem("", after.number, id).buffer);
  await expect(row(after.number).getByText("Read", { exact: true })).toBeVisible({ timeout: 50_000 });
  expect(existsSync(before.file) && existsSync(after.file)).toBe(true);
  await watch.click();
  await expect(watch).not.toBeChecked();
  await row(after.number).getByRole("link", { name: after.number }).click();
  await expect(page.getByText("₹18,960").first()).toBeVisible();
  rmSync(before.file);
  rmSync(after.file);
});

/** Stands in for GeM: the browser never reaches it. `answer` gives the PDF, or null for a page that is not a PDF. */
async function insteadOfGem(page: Page, answer: (n: string) => Buffer | null) {
  await page.context().route("https://bidplus.gem.gov.in/**", async (route) => {
    const n = route.request().url().split("/").pop()!;
    const file = answer(n);
    if (!file) return route.fulfill({ status: 403, contentType: "text/html", body: "<h1>Please wait and try again</h1>" });
    await route.fulfill({ contentType: "application/pdf", headers: { "Content-Disposition": `attachment; filename=GeM-Bidding-${n}.pdf` }, body: file });
  });
}
type Pdfs = { read: number; waiting: { bid_id: number; bid_number: string; url: string }[]; folder: boolean; fetching: boolean };

test("Fetch bids also brings the PDF of every bid, and the app reads them meanwhile", async ({ page }) => {
  test.skip(!DOWNLOADS || !FETCH, "E2E_DOWNLOADS or E2E_APIFY is not set");
  test.setTimeout(240_000);
  const id = String(Date.now()).slice(-8);
  const restore = await onlyKeywords(page, `Bench ${id}`, `Stool ${id}`);
  const files = new Set<string>();
  try {
    // Other tests leave bids behind. Here only the new ones are asked for.
    const before = new Set(((await (await page.request.get("/api/gem/pdfs")).json()) as Pdfs).waiting.map((w) => w.bid_id));
    let first = 0;
    await page.context().route("**/api/gem/pdfs", async (route) => {
      const all: Pdfs = await (await route.fetch()).json();
      const waiting = all.waiting.filter((w) => !before.has(w.bid_id));
      first ||= waiting[0]?.bid_id ?? 0;
      await route.fulfill({ json: { ...all, waiting } });
    });
    await insteadOfGem(page, (n) => {
      files.add(join(DOWNLOADS!, `GeM-Bidding-${n}.pdf`));
      return fromGem("", `GEM/2026/B/${n}`, `${id} ${n}`).buffer;
    });
    page.on("download", (d) => d.saveAs(join(DOWNLOADS!, d.suggestedFilename()))); // as the person's own browser does
    let windows = 0;
    page.on("popup", () => (windows += 1));

    await page.goto("/uploads");
    const watch = page.getByRole("switch", { name: "Watch the Downloads folder" });
    if (!(await watch.isChecked())) await watch.click();
    await expect(watch).toBeChecked();
    await page.goto("/inbox");
    await page.getByRole("button", { name: "Fetch bids" }).click();
    const dialog = page.getByRole("dialog", { name: "Fetch bids from GeM" });
    await expect(dialog.getByText("PDF of every bid")).toBeVisible();
    await dialog.getByRole("button", { name: "Start fetching" }).click();
    await expect(dialog.getByRole("status", { name: "PDFs" })).toBeVisible();
    await expect(dialog.getByText(/keyword [12] of 2/)).toBeVisible();
    // The first PDFs are read while the bids are still being fetched.
    await expect(dialog.getByRole("status", { name: "PDFs" })).toHaveText(/^[1-5] of [1-6] PDFs read/, { timeout: 60_000 });
    await dialog.getByRole("button", { name: /Close window|Cancel/ }).click();
    const panel = section(page, "Bid PDFs");
    await expect(panel.getByRole("status")).toHaveText(/ PDFs read/);
    await page.getByRole("link", { name: /^My bids/ }).first().click(); // it goes on while the person works
    await page.getByRole("link", { name: /^Home/ }).first().click();
    await expect.poll(async () => ((await (await page.request.get("/api/gem/pdfs")).json()) as Pdfs).waiting.filter((w) => !before.has(w.bid_id)).length + (files.size < 6 ? 1 : 0), { timeout: 120_000 }).toBe(0);
    await expect(panel).toBeHidden({ timeout: 40_000 }); // all six are read
    expect([files.size, windows]).toEqual([6, 0]);

    await page.goto(`/bids/${first}`);
    await page.getByText("More from the bid PDF").click();
    await page.getByText("2 specifications").click();
    await expect(page.getByText("450 mm").first()).toBeVisible();
    await expect(page.getByText("OPTION CLAUSE", { exact: false }).first()).toBeVisible();
  } finally {
    await page.request.put("/api/gem-downloads", { headers: HEADERS, data: { enabled: false } });
    files.forEach((f) => rmSync(f, { force: true }));
    await restore();
  }
});

test("when GeM sends a page and no PDF, it stops, and then shows that page in a small window", async ({ page }) => {
  test.setTimeout(90_000);
  await login(page, "executive");
  let asked = 0;
  let folder = false;
  await page.context().route("**/api/gem/pdfs", (route) => route.fulfill({ json: { read: 0, folder, fetching: false, waiting: [1, 2, 3].map((n) => ({ bid_id: n, bid_number: `GEM/2026/B/${n}`, url: `https://bidplus.gem.gov.in/showbidDocument/${n}` })) } }));
  await insteadOfGem(page, () => { asked += 1; return null; });
  await page.goto("/inbox");
  const panel = section(page, "Bid PDFs");
  await expect(panel.getByText("3 open bids are without their PDF")).toBeVisible();
  await expect(panel.getByRole("button")).toHaveCount(0);
  await expect(panel.getByRole("link", { name: "Turn on the Downloads folder first" })).toHaveAttribute("href", "/uploads");

  folder = true;
  await page.reload();
  await panel.getByRole("button", { name: "Read all PDFs" }).click();
  await expect(panel.getByRole("alert")).toContainText("GeM did not send the PDF", { timeout: 20_000 });
  expect(asked).toBe(1); // nothing more is asked for
  const [small] = await Promise.all([page.waitForEvent("popup"), panel.getByRole("button", { name: "Go on" }).click()]);
  await expect(small.getByText("Keep this window open.")).toBeVisible();
  await expect(panel.getByRole("alert")).toContainText("Read it in the small window", { timeout: 20_000 });
  await expect(small.getByText("Please wait and try again")).toBeVisible();
  expect(await small.evaluate(() => window.opener)).toBe(null);
  expect(asked).toBe(2);

  await page.evaluate(() => { window.open = () => null; });
  await panel.getByRole("button", { name: "Go on" }).click();
  await expect(panel.getByRole("alert")).toContainText("Allow pop-ups");
  await fits(page);
  await page.setViewportSize(PHONE);
  await expect(panel).toBeHidden();
  await fits(page);
});
