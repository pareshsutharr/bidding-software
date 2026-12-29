import { expect, test } from "vitest";
import { mutedAfter } from "./alerts";

const kinds = [
  { kind: "deadline", label: "", muted: ["email"] },
  { kind: "change", label: "", muted: ["whatsapp"] },
];

test("turning an alert off keeps the other choices", () => {
  expect(mutedAfter(kinds, "email", "change", false)).toEqual({ email: ["deadline", "change"], whatsapp: ["change"] });
  expect(mutedAfter(kinds, "email", "deadline", true)).toEqual({ email: [], whatsapp: ["change"] });
  expect(mutedAfter(kinds, "email", "deadline", false)).toEqual({ email: ["deadline"], whatsapp: ["change"] });
});
