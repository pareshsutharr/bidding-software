import { expect, test, type Page } from "@playwright/test";

async function logIn(page: Page, who: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${who}@example.com`);
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

test("the search box at the top finds tenders and pages", async ({ page }) => {
  await logIn(page, "executive");
  const finder = page.getByRole("combobox", { name: "Find a tender or page" });
  const list = page.getByRole("listbox", { name: "Tenders and pages found" });
  const words = page.getByLabel(/Search/);

  // A page, chosen with the keyboard.
  await page.keyboard.press("ControlOrMeta+k");
  await expect(finder).toBeFocused();
  await finder.fill("catalogue");
  await expect(list.getByRole("option", { name: /Catalogue/ }).first()).toBeVisible();
  await finder.press("ArrowDown");
  await finder.press("Enter");
  await expect(page).toHaveURL(/\/catalogue/);
  await expect(finder).toHaveValue("");

  // One tender, chosen with the mouse.
  await finder.fill("GEM/");
  const first = list.getByRole("option").filter({ hasText: "GEM/" }).first();
  const number = (await first.innerText()).match(/GEM\/\S+/)![0];
  await first.click();
  await expect(page).toHaveURL(/\/bids\/\d+/);
  await expect(page.getByText(number).first()).toBeVisible();

  // Enter lists everything that fits, and a second search replaces the first.
  await finder.fill(number);
  await finder.press("Enter");
  await expect(page).toHaveURL(/\/bids\?closing=all&q=/);
  await expect(words).toHaveValue(number);
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await finder.fill("no such tender anywhere");
  await expect(page.getByText("No tender or page fits.")).toBeVisible();
  await finder.press("Enter");
  await expect(words).toHaveValue("no such tender anywhere");
  await page.getByRole("button", { name: "Clear" }).first().click();
  await expect(words).toHaveValue("");
  await expect(page.locator("tbody tr").first()).toBeVisible();
});

test("the menu on a phone opens, closes and leads to a page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await logIn(page, "manager");
  const menu = page.getByRole("dialog");
  await page.getByRole("button", { name: "Menu" }).click();
  await expect(menu.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
  await menu.getByRole("button", { name: "Close the menu" }).click();
  await expect(menu).toHaveCount(0);
  await page.getByRole("button", { name: "Menu" }).click();
  await menu.getByRole("link", { name: "Reports" }).click();
  await expect(page).toHaveURL(/reports/);
  await expect(menu).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Reports", exact: true })).toBeVisible();
});

test("dark mode is turned on with the button and stays on", async ({ page }) => {
  await logIn(page, "manager");
  const html = page.locator("html");
  const toggle = page.getByRole("button", { name: "Switch between light and dark mode" });
  await expect(html).not.toHaveClass(/dark/);
  await toggle.click();
  await expect(html).toHaveClass(/dark/);
  await page.reload();
  await expect(html).toHaveClass(/dark/);
  await toggle.click();
  await expect(html).not.toHaveClass(/dark/);
});
