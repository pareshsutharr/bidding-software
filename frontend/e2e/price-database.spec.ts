import { expect, test } from "@playwright/test";
import { addBid, fits, home, logIn, next, PHONE, section, send, step } from "./app";

// The app must run with GOOGLE_SHEETS_URL set to the stand-in: `python -m tests.fake_sheets 4020`.
test.skip(!process.env.E2E_SHEETS, "set E2E_SHEETS=1 when the api asks the fake Google");
const link = (kind: string) => `https://docs.google.com/spreadsheets/d/${kind}-0123456789-abcdefgh/edit?usp=sharing`;
const FLOOR = "Database 1: Floor price", CEILING = "Database 2: Ceiling price";

test("connect both sheets, and fill the lowest and highest price of a bid from them", async ({ page }) => {
  test.setTimeout(150_000);
  await logIn(page, "manager");
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Price database/ }).click();
  await expect(page).toHaveURL(/\/price-database$/);

  // A private sheet, and then a link that is something else. Neither is ever called connected.
  const floor = section(page, FLOOR);
  if (await floor.getByRole("button", { name: "Change the link" }).isVisible().catch(() => false)) await floor.getByRole("button", { name: "Change the link" }).click();
  await floor.getByLabel("Link of the Google Sheet").fill("https://docs.google.com/spreadsheets/d/private-0123456789-abcdefgh/edit");
  await floor.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(floor.getByText(/this sheet is private.*Anyone with the link/)).toBeVisible();
  await floor.getByLabel("Link of the Google Sheet").fill("https://example.com/prices");
  await floor.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(floor.getByText(/not the link of a Google Sheet/)).toBeVisible();

  for (const [name, kind, count] of [[FLOOR, "floor", "5 prices"], [CEILING, "ceiling", "14 finished bids"]]) {
    const part = section(page, name);
    if (kind === "ceiling" && await part.getByRole("button", { name: "Change the link" }).isVisible()) await part.getByRole("button", { name: "Change the link" }).click();
    await part.getByLabel("Link of the Google Sheet").fill(link(kind));
    await part.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(part.getByText("Connected", { exact: true })).toBeVisible();
    await expect(part.getByText(count)).toBeVisible();
    await expect(part.getByRole("link", { name: new RegExp(`${kind}-0123456789`) })).toHaveAttribute("rel", /noopener/);
  }
  await floor.getByRole("button", { name: "Read again now" }).click();
  await expect(page.getByText("Up to date: 5 prices.")).toBeVisible();
  await page.goto("/settings");
  await expect(page.getByText("Floor: connected")).toBeVisible();
  await expect(page.getByText("Ceiling: connected")).toBeVisible();

  // A bid with an item in both sheets, one in the ceiling sheet only, and one in neither.
  const id = await addBid(page, `GEM/2026/B/9${String(Date.now()).slice(-8)}`);
  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(page.getByText("Preparing", { exact: true })).toBeVisible();
  for (const [title, quantity] of [["Towel white", "25"], ["Revolving Chair (V5)", "12"], ["Room Freshener", "5"]])
    await send(page, "POST", `/bids/${id}/lines`, { title, quantity, unit: "Nos", specs: [] });
  await page.reload();
  await step(page, "Price");
  const items = section(page, "Items");
  await items.getByRole("button", { name: /exactly|as the buyer asks/i }).first().click();
  const price = section(page, "Our price");
  const [towel, chair] = [price.getByRole("group", { name: "Price database" }).nth(0), price.getByRole("group", { name: "Price database" }).nth(1)];

  // Several towels are white, so the person chooses. That fills the lowest rate.
  await towel.getByLabel("Floor price:").selectOption({ label: "₹39.1: Hand Towel, 100 g · 16*24 inch · Unbranded · Cotton · White" });
  await expect(price.getByLabel("Lowest").nth(0)).toHaveValue("39.10");
  await expect(towel.getByText("Filled in as lowest")).toBeVisible();
  await expect(towel.getByText(/For 0-300 pieces, with GST, checked/)).toBeVisible();
  await expect(chair.getByText("Floor price: not found.")).toBeVisible();
  await chair.getByRole("button", { name: "Use as highest" }).click();
  await expect(price.getByLabel("Highest").nth(1)).toHaveValue("7350");
  await chair.getByText(/^Show the bids/).click();
  await expect(chair.getByText("Test Hospital").first()).toBeVisible();
  await expect(price.getByText("Price database: not found for this item.")).toHaveCount(1);

  // It stays a suggestion: the person changes it, and it is saved like any other limit.
  await price.getByLabel("Lowest").nth(0).fill("41");
  await expect(towel.getByText("Filled in as lowest")).toBeHidden();
  await price.getByRole("button", { name: "Save without approving" }).click();
  await expect(page.getByText("Saved.")).toBeVisible();
  await page.reload();
  await expect(price.getByLabel("Lowest").nth(0)).toHaveValue("41");
  await expect(price.getByLabel("Highest").nth(1)).toHaveValue("7350");

  // On a phone nothing sticks out.
  await page.setViewportSize(PHONE);
  await fits(page, "price step");
  await page.goto("/price-database");
  await expect(section(page, FLOOR).getByText("Connected", { exact: true })).toBeVisible();
  await fits(page, "price database");
});

test("an executive never gets anything about the price sheets", async ({ page }) => {
  const seen: string[] = [];
  page.on("request", (r) => { if (/price-(sheets|help)/.test(r.url())) seen.push(r.url()); });
  await logIn(page, "executive");
  await page.goto("/settings");
  await expect(page.getByRole("link", { name: /^Keywords/ })).toBeVisible();
  await expect(page.getByText("Price database")).toBeHidden();
  await page.goto("/price-database");
  await expect(page.getByText("Only managers can open this page.")).toBeVisible();
  expect((await page.request.get("/api/price-sheets")).status()).toBe(403);
  await page.goto("/");
  await expect(home(page)).toBeVisible();
  expect(seen).toEqual([]);
});
