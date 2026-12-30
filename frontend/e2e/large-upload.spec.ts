import { expect, test } from "@playwright/test";
import { logIn } from "./app";
import { pdf } from "./pdf";

test("a PDF of over 10 MB can be uploaded, and pages break no browser rule", async ({ page }) => {
  const broken: string[] = [];
  page.on("console", (m) => { if (/Content Security Policy|Refused to/i.test(m.text())) broken.push(m.text()); });
  await logIn(page, "executive");
  // Bytes after the end of a PDF are allowed, so this makes a small PDF large.
  const buffer = Buffer.concat([pdf("ISO certificate"), Buffer.alloc(12 * 1024 * 1024, "% padding\n")]);
  const sent = await page.request.post("/api/documents", { headers: { "X-Requested-With": "gem-bids" }, multipart: { files: { name: `large-${Date.now()}.pdf`, mimeType: "application/pdf", buffer } } });
  expect(sent.status(), await sent.text()).toBe(201);
  for (const path of ["/", "/inbox", "/my-tenders", "/documents", "/reports", "/catalogue", "/settings"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  expect(broken).toEqual([]);
});
