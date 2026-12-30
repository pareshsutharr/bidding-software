import type { FactKind } from "./types";

const ZONE = "Asia/Kolkata";
const dateTime = new Intl.DateTimeFormat("en-IN", {
  timeZone: ZONE,
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

// Intl accepts decimal text and keeps every digit; the TypeScript types only allow literals.
type Decimal = Parameters<Intl.NumberFormat["format"]>[0];
const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 2 });
const plain = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 });

export const UNKNOWN = "Not known";

export const formatDateTime = (iso: string | null) => (iso ? `${dateTime.format(new Date(iso))} IST` : UNKNOWN);
const onlyDate = new Intl.DateTimeFormat("en-IN", { timeZone: ZONE, day: "2-digit", month: "short", year: "numeric" });
/** A date without a time is saved as the last minute of the closing day, or the first minute of any other day. */
export const timeNotKnown = (iso: string) => /T(23:59|00:00)$/.test(toIstInput(iso));
/** For the dates of a bid, where often only the day is known. */
export const formatBidDate = (iso: string | null) => (iso && timeNotKnown(iso) ? `${onlyDate.format(new Date(iso))}, time not known` : formatDateTime(iso));
const day = new Intl.DateTimeFormat("en-IN", { timeZone: "UTC", day: "2-digit", month: "short", year: "numeric" });
/** A calendar date such as 2027-03-31, which has no time zone. */
export const formatDate = (date: string) => day.format(new Date(`${date}T00:00:00Z`));
const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
export const formatDollars = (value: string) => dollars.format(value as unknown as Decimal);
export const formatMoney = (value: string | null) => (value === null ? UNKNOWN : rupees.format(value as unknown as Decimal));
export const formatNumber = (value: string | number | null) =>
  value === null ? UNKNOWN : plain.format(value as unknown as Decimal);

/** Digits of a plain decimal as a whole number of `places`-th parts, or null if it is not one. */
function scaled(text: string, places: number): bigint | null {
  const match = /^(\d+)(?:\.(\d*))?$/.exec(text.trim());
  if (!match || /[1-9]/.test((match[2] ?? "").slice(places))) return null;
  return BigInt(match[1] + (match[2] ?? "").slice(0, places).padEnd(places, "0"));
}
/** Sum of quantity x rate, worked out on whole numbers so no paisa is lost. Null if anything is missing. */
export function totalOf(rows: { quantity: string | null; rate: string }[]): string | null {
  let paise = BigInt(0);
  for (const { quantity, rate } of rows) {
    const q = scaled(quantity ?? "", 3);
    const r = scaled(rate, 2);
    if (q === null || r === null) return null;
    paise += (q * r + BigInt(500)) / BigInt(1000);
  }
  return `${paise / BigInt(100)}.${String(paise % BigInt(100)).padStart(2, "0")}`;
}

/** Compares two amounts without rounding. False if one of them is not an amount. */
export function isMore(a: string, b: string): boolean {
  const [x, y] = [scaled(a, 2), scaled(b, 2)];
  return x !== null && y !== null && x > y;
}
/** Whether two amounts are the same, so 100 and 100.00 are. */
export const isSame = (a: string, b: string) => scaled(a, 2) !== null && scaled(a, 2) === scaled(b, 2);

const STATUS_LABELS: Record<string, string> = {
  SHORTLISTED: "Accepted",
  GO_PENDING: "Waiting for approval",
  RATE_PENDING: "Price waiting for approval",
  FILTERED_OUT: "Not for us",
};
export const formatStatus = (status: string) => {
  if (STATUS_LABELS[status]) return STATUS_LABELS[status];
  const text = status.replaceAll("_", " ").toLowerCase();
  return text[0].toUpperCase() + text.slice(1);
};

const BID_TYPES: Record<string, string> = { product: "Product", service: "Service", boq: "BOQ" };
export const formatBidType = (type: string | null) => (type ? (BID_TYPES[type] ?? type) : UNKNOWN);

export type Urgency = "closed" | "urgent" | "soon" | "normal" | "unknown";

/** `onlyDay`: the time of day is not known, so hours are not counted. */
export function timeLeft(iso: string | null, now: number, onlyDay = false): { text: string; urgency: Urgency } {
  if (!iso) return { text: "Deadline not known", urgency: "unknown" };
  const minutes = Math.floor((new Date(iso).getTime() - now) / 60_000);
  if (minutes < 0) return { text: "Closed", urgency: "closed" };
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  if (onlyDay) return { text: days > 0 ? `${days} d left` : "Closes today", urgency: minutes < 1440 ? "urgent" : minutes < 4320 ? "soon" : "normal" };
  const text = days > 0 ? `${days} d ${hours} h left` : hours > 0 ? `${hours} h ${minutes % 60} min left` : `${minutes} min left`;
  return { text, urgency: minutes < 1440 ? "urgent" : minutes < 4320 ? "soon" : "normal" };
}

/** "Demo Admin" is "DA": first and last name, for the round picture of a person. */
export const initials = (name: string) => name.trim().split(/\s+/).filter((_, i, all) => i === 0 || i === all.length - 1).map((w) => w[0]).join("").toUpperCase();

/** How long ago something happened, for a quick glance. */
export function timeAgo(iso: string, now: number): string {
  const minutes = Math.floor((now - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  return minutes < 1440 ? `${Math.floor(minutes / 60)} h ago` : `${Math.floor(minutes / 1440)} d ago`;
}

/** For <input type="datetime-local">, which has no time zone: always shown and read as IST. */
export function toIstInput(iso: string | null): string {
  if (!iso) return "";
  const text = new Intl.DateTimeFormat("sv-SE", {
    timeZone: ZONE,
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(iso));
  return text.replace(" ", "T");
}
export const fromIstInput = (value: string) => (value ? `${value}:00+05:30` : null);

export const formatSize = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const ISO_DATE = /^\d{4}-\d\d-\d\dT/;
export function formatChange(field: string, value: string | boolean | null): string {
  if (value === null) return "not known";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (ISO_DATE.test(value)) return formatBidDate(value);
  if (field === "Estimated value" || field === "EMD") return formatMoney(value);
  if (field === "Quantity") return formatNumber(value);
  return value;
}

export function formatFact(kind: FactKind, value: string | boolean): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (kind === "money") return formatMoney(value);
  if (kind === "number") return formatNumber(value);
  if (kind === "percent") return `${formatNumber(value)}%`;
  if (kind === "date") return formatBidDate(value);
  return value;
}
