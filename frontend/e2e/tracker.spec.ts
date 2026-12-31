// The Tender Tracker. The second test needs the stand-in for Apify, like the button in gem-bids.spec.ts, and
// submitted bids that are closed, one of them with a number that ends in 1. Then set E2E_TRACKER=1.
import { expect, test } from "@playwright/test";
import { fits, logIn, PHONE } from "./app";

test("the menu leads to the tracker, a count filters the list, and the log is one press away", async ({ page }) => {
  await logIn(page, "manager");
  await page.goto("/my-tenders");
  await page.getByRole("navigation", { name: "My bids" }).getByRole("link", { name: "Tender Tracker" }).click();
  await expect(page.getByRole("heading", { name: "Tender Tracker", level: 1 })).toBeVisible();
  const preparing = page.getByRole("button", { name: /^Preparing: / });
  await preparing.click();
  await expect(page).toHaveURL(/show=preparing/);
  await expect(preparing).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Show all" }).click();
  await expect(preparing).toHaveAttribute("aria-pressed", "false");
  await page.getByRole("tab", { name: "Update log" }).click();
  await expect(page.getByText("Daily update at 9:00")).toBeVisible();
  await expect(page.getByLabel("Most in a day (US$)")).toHaveCount(0); // for admins only
  await page.setViewportSize(PHONE);
  await fits(page, "log");
  await page.goto("/tender-tracker");
  await expect(preparing).toBeVisible();
  await fits(page, "tenders");
});

test("Update Status brings in the stages from GeM", async ({ page }) => {
  test.skip(!process.env.E2E_TRACKER, "needs the stand-in for Apify and submitted bids that are closed");
  test.setTimeout(120_000);
  await logIn(page, "executive");
  await page.goto("/tender-tracker");
  await page.getByRole("button", { name: "Update Status" }).click();
  await expect(page.getByRole("button", { name: "Updating…" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Update Status" })).toBeEnabled({ timeout: 100_000 });
  await page.getByRole("button", { name: /^Technical Stage: [1-9]/ }).click();
  await page.getByRole("listitem").filter({ hasText: "Technical Stage" }).first().getByRole("button", { name: /^History of / }).click();
  await expect(page.getByText("GeM says: Technical evaluation (closed)")).toBeVisible();
  await expect(page.getByText("First seen as").first()).toBeVisible();
});
