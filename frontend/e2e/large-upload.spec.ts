import { expect, test } from "@playwright/test";
import { pdf } from "./pdf";

test("a PDF of over 10 MB can be uploaded, and pages break no browser rule", async ({ page }) => {
  const broken: string[] = [];
  page.on("console", (m) => { if (/Content Security Policy|Refused to/i.test(m.text())) broken.push(m.text()); });
  await page.goto("/login");
  await page.getByLabel("Email").fill("executive@example.com");
  await page.getByLabel("Password").fill("demo-password-123");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  // Bytes after the end of a PDF are allowed, so this makes a small PDF large.
  const buffer = Buffer.concat([pdf("ISO certificate"), Buffer.alloc(12 * 1024 * 1024, "% padding\n")]);
  const sent = await page.request.post("/api/documents", { headers: { "X-Requested-With": "gem-bids" }, multipart: { files: { name: `large-${Date.now()}.pdf`, mimeType: "application/pdf", buffer } } });
  expect(sent.status(), await sent.text()).toBe(201);
  for (const path of ["/", "/inbox", "/documents", "/reports", "/catalogue"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  expect(broken).toEqual([]);
});
