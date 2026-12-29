import { expect, it } from "vitest";
import { ranksByPrice } from "./ranks";

it("ranks by price: equal prices share a rank and an unknown price has none", () => {
  expect(ranksByPrice(["11800", "9000.5", null, "11800.00", "12000", ""])).toEqual(["2", "1", "", "2", "4", ""]);
});
