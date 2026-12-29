import { expect, test } from "vitest";
import { safeNext } from "./safe-next";

const here = "https://bids.test";

test("only addresses of this site are followed after login", () => {
  expect(safeNext("/bids/5?tab=rate", here)).toBe(`${here}/bids/5?tab=rate`);
  for (const bad of [null, "", "//evil.test", "/\\evil.test", "https://evil.test/", "javascript:alert(1)", "http://"]) expect(safeNext(bad, here)).toBe("/");
  for (const odd of ["/.//evil.test", "/x/..//evil.test"]) expect(new URL(safeNext(odd, here), here).origin).toBe(here);
});
