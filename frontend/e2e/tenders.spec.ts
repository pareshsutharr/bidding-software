import { expect, test } from "@playwright/test";
import { addBid, fits, home, logIn, next, PHONE, section } from "./app";

test("a keyword finds a bid, and one press puts it under My bids", async ({ page }) => {
  const id = String(Date.now()).slice(-8);
  const word = `zebra${id}`;
  const closing = { "Closing time (IST)": "2030-01-15T15:00" };
  await logIn(page, "executive");
  await addBid(page, `GEM/2026/B/1${id}`, { Items: `${word} sofa`, ...closing });
  await addBid(page, `GEM/2026/B/2${id}`, { Items: `Repair of ${word} sofa`, ...closing });

  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("link", { name: /^Keywords/ }).click();
  await page.getByRole("button", { name: "Add keyword" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Keyword", { exact: true }).fill(word);
  await dialog.getByLabel("How to match").selectOption("exact");
  await dialog.getByLabel(/Leave out/).fill("repair, branded");
  await dialog.getByRole("button", { name: "Save keyword" }).click();
  const row = page.getByRole("listitem").filter({ hasText: word });
  await expect(row.getByText("1 bid matches")).toBeVisible({ timeout: 45_000 });
  await expect(row.getByText("Leave out:")).toBeVisible();
  await expect(row.getByText("repair", { exact: true })).toBeVisible();
  await expect(row.getByText("branded", { exact: true })).toBeVisible();

  await page.goto(`/bids?q=${word}`);
  await expect(page.getByText(`Matched: exact word "${word}"`)).toHaveCount(1);
  await page.getByRole("link", { name: `${word} sofa`, exact: true }).click();
  const score = section(page, "Score").getByRole("listitem");
  await expect(score.filter({ hasText: "Keyword match" })).toContainText("20 of 20");
  await expect(score.filter({ hasText: "Minimum turnover" }).getByLabel("Needs info")).toBeVisible();

  await next(page).getByRole("button", { name: "Accept this bid" }).click();
  await expect(page.getByText("Waiting for approval", { exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: /^My bids/ }).first().click();
  const mine = section(page, "Needs you").getByRole("listitem").filter({ hasText: `GEM/2026/B/1${id}` });
  await expect(mine.getByText("Add the bid PDF")).toBeVisible();
  await expect(mine.getByRole("list", { name: "Steps" })).toContainText("Papers: to do now");

  await page.goto("/keywords");
  page.on("dialog", (d) => d.accept());
  await page.getByRole("button", { name: `Delete ${word}` }).click();
  await expect(page.getByRole("button", { name: `Delete ${word}` })).toHaveCount(0);
});

test("a bid that is not for us needs a reason, and can come back", async ({ page }) => {
  await logIn(page, "executive");
  await page.getByRole("link", { name: "Find bids" }).click();
  await page.getByRole("tab", { name: "All", exact: true }).click();
  const no = page.getByRole("button", { name: /^Not for us: GEM/ }).first();
  const number = (await no.getAttribute("aria-label"))!.replace("Not for us: ", "");
  const again = page.getByRole("button", { name: `Not for us: ${number}` });
  await again.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Not for us", exact: true })).toBeDisabled();
  await dialog.getByRole("button", { name: "Too far away" }).click(); // a usual reason takes one press
  await expect(page.getByText(`${number} moved to Not for us.`)).toBeVisible();
  await expect(again).toHaveCount(0);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByText(`${number} is back.`)).toBeVisible();

  await again.click();
  await dialog.getByLabel("Another reason").fill("Outside our range");
  await dialog.getByRole("button", { name: "Not for us", exact: true }).click();
  await expect(again).toHaveCount(0);
  await page.goto(`/bids?closing=all&q=${encodeURIComponent(number)}`);
  await expect(page.locator("tbody").getByText("Not for us")).toBeVisible();
  await page.locator("tbody a").first().click();
  await expect(page.getByRole("heading", { name: "This bid is not for us" })).toBeVisible();
  await expect(page.getByText("Reason: Outside our range")).toBeVisible();
  await page.getByRole("button", { name: "Bring back" }).click();
  await expect(next(page).getByRole("heading", { name: "Do we want this bid?" })).toBeVisible();
});

test("criteria must add up to 100, and only an admin can change them", async ({ page }) => {
  await logIn(page, "executive");
  await page.goto("/scoring");
  await expect(page.getByLabel("Points for EMD amount")).toBeDisabled();
  await logIn(page, "admin");
  await page.goto("/scoring");
  await page.getByLabel("Points for EMD amount").fill("9");
  await expect(page.getByText("104 of 100 points")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save profile and criteria" })).toBeDisabled();
});

test("every page fits a phone, and the bar at the bottom leads to the daily ones", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await logIn(page, "manager");
  await fits(page, "/");
  for (const [path, name] of [["/inbox", "New bids"], ["/bids", "All bids"], ["/rejected", "Not for us"], ["/my-tenders", "My bids"], ["/submissions", "Submitted and results"], ["/keywords", "Keywords"], ["/scoring", "Company profile and scoring"], ["/activity", "Activity log"], ["/settings", "Settings"], ["/alerts", "My alerts"]]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name, exact: true, level: 1 })).toBeVisible();
    await fits(page, path);
  }
  const bar = page.getByRole("navigation", { name: "Main, short" });
  await bar.getByRole("link", { name: /^Find bids/ }).click();
  await expect(page).toHaveURL(/inbox/);
  await bar.getByRole("link", { name: "Home" }).click();
  await expect(home(page)).toBeVisible();
});
