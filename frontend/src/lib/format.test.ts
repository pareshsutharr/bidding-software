import { describe, expect, it } from "vitest";
import { formatBidDate, formatChange, formatDateTime, formatMoney, formatNumber, formatFact, fromIstInput, initials, timeAgo, timeLeft, toIstInput, totalOf } from "./format";

describe("format", () => {
  it("uses Indian grouping and keeps every digit", () => {
    expect(formatMoney("12345678.75")).toBe("₹1,23,45,678.75");
    expect(formatMoney("9007199254740993.01")).toBe("₹9,00,71,99,25,47,40,993.01");
    expect(formatNumber("1200.000")).toBe("1,200");
    expect(formatMoney(null)).toBe("Not known");
  });

  it("shows IST whatever the computer's zone", () => {
    expect(formatDateTime("2026-12-31T20:00:00Z")).toContain("01:30");
    expect(toIstInput("2026-12-31T20:00:00Z")).toBe("2027-01-01T01:30");
    expect(new Date(fromIstInput("2027-01-01T01:30")!).toISOString()).toBe("2026-12-31T20:00:00.000Z");
  });

  it("grades deadlines", () => {
    const now = Date.parse("2026-12-28T00:00:00Z");
    expect(timeLeft("2026-12-28T05:30:00Z", now)).toEqual({ text: "5 h 30 min left", urgency: "urgent" });
    expect(timeLeft("2026-12-30T00:00:00Z", now).urgency).toBe("soon");
    expect(timeLeft("2027-01-10T00:00:00Z", now).urgency).toBe("normal");
    expect(timeLeft("2026-12-27T00:00:00Z", now).urgency).toBe("closed");
    expect(timeLeft(null, now).urgency).toBe("unknown");
  });

  it("labels changes", () => {
    expect(formatChange("EMD", "50000")).toBe("₹50,000");
    expect(formatChange("Reverse auction", true)).toBe("Yes");
    expect(formatChange("Item", null)).toBe("not known");
  });
});

it("facts", () => {
  expect(formatFact("money", "1234567.50")).toBe("₹12,34,567.5");
  expect(formatFact("percent", "2.50")).toBe("2.5%");
  expect(formatFact("yes_no", false)).toBe("No");
  expect(formatFact("date", "2026-12-28T09:30:00Z")).toContain("15:00 IST");
});

it("adds up rates to the paisa, and gives nothing when a rate is missing", () => {
  expect(totalOf([{ quantity: "10.000", rate: "2000.10" }, { quantity: "0.333", rate: "0.05" }])).toBe("20001.02");
  expect(totalOf([{ quantity: "900719925474", rate: "9999999.99" }])).toBe("9007199245732800745.26");
  expect(totalOf([{ quantity: "10", rate: "" }])).toBeNull();
  expect(totalOf([{ quantity: null, rate: "5" }])).toBeNull();
  expect(totalOf([{ quantity: "1", rate: "10.555" }])).toBeNull();
});

it("says when only the date of a bid is known", () => {
  expect(formatBidDate("2026-12-28T18:29:00Z")).toBe("28 Dec 2026, time not known"); // 23:59 IST
  expect(formatBidDate("2026-12-11T18:30:00Z")).toBe("12 Dec 2026, time not known"); // 00:00 IST
  expect(formatBidDate("2026-12-28T11:30:00Z")).toContain("17:00");
  expect(formatBidDate(null)).toBe("Not known");
  const now = new Date("2026-12-28T00:00:00Z").getTime();
  expect(timeLeft("2026-12-28T18:29:00Z", now, true)).toEqual({ text: "Closes today", urgency: "urgent" });
  expect(timeLeft("2026-12-31T18:29:00Z", now, true).text).toBe("3 d left");
  expect(timeLeft("2026-12-27T18:29:00Z", now, true).text).toBe("Closed");
});

describe("timeAgo", () => {
  const now = Date.parse("2026-12-28T10:00:00Z");
  it.each([
    ["2026-12-28T09:59:40Z", "just now"],
    ["2026-12-28T10:00:30Z", "just now"], // a clock that is a little ahead
    ["2026-12-28T09:15:00Z", "45 min ago"],
    ["2026-12-28T07:01:00Z", "2 h ago"],
    ["2026-12-25T09:00:00Z", "3 d ago"],
  ])("%s", (at, text) => expect(timeAgo(at, now)).toBe(text));
});

describe("initials", () => {
  it("takes the first and the last name", () => {
    expect(initials("Demo Admin")).toBe("DA");
    expect(initials(" asha  b. patel ")).toBe("AP");
    expect(initials("Ravi")).toBe("R");
  });
});
