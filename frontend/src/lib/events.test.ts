import { expect, it } from "vitest";
import { describeEvent } from "./events";

const copied = (details: Record<string, unknown>) => describeEvent({ action: "bid.taken_over", details: { app: "GeM Tender IQ", from: "NEW", kept: false, ...details } });

it("says who decided on a copied tender, and when", () => {
  expect(copied({ to: "FILTERED_OUT", by: "Asha", at: "2026-12-14T08:00:00+00:00", filed_under: "Furniture" }))
    .toBe("Copied from GeM Tender IQ. Asha rejected it there on 14 Dec 2026, 13:30 IST. Filed there under Furniture.");
  expect(copied({ to: "SUBMITTED", by: "Asha", at: "2026-12-15T08:00:00+00:00", approved_by: "Ravi", approved_at: "2026-12-14T08:00:00+00:00" }))
    .toBe("Copied from GeM Tender IQ. Ravi approved it there on 14 Dec 2026, 13:30 IST, and Asha marked it as submitted on 15 Dec 2026, 13:30 IST.");
  expect(copied({ to: "NEW", by: null, at: null })).toBe("Copied from GeM Tender IQ. It was filed there as a reverse auction.");
  expect(copied({ to: "FILTERED_OUT", by: "Asha", at: null, kept: true })).toContain("The decision made in this app was kept.");
});
