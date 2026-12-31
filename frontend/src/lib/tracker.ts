/** What the Tender Tracker shows. */
export type Category = "preparing" | "submitted" | "awaiting" | "technical" | "financial" | "awarded" | "cancelled";
export type TrackerRun = {
  id: number;
  daily: boolean;
  started_by: string | null;
  status: "running" | "succeeded" | "partial" | "failed";
  message: string;
  started_at: string;
  finished_at: string | null;
  total: number;
  checked: number;
  changed: number;
  unchanged: number;
  failed: number;
  skipped: number;
  cost_usd: string;
  problems: { bid_id: number; bid_number: string; error: string }[];
};
export type TrackerLimits = { daily: boolean; daily_limit_usd: string; monthly_limit_usd: string };
export type Tracker = {
  counts: Record<Category, number>;
  participated: number;
  to_check: number;
  last: TrackerRun | null;
  running: TrackerRun | null;
  stalled: boolean;
  settings: TrackerLimits & { spent_today: string; spent_month: string };
};
export type TrackedBid = {
  id: number;
  bid_number: string;
  title: string | null;
  buyer: string | null;
  is_mock: boolean;
  status: string;
  category: Category;
  closes_at: string | null;
  submitted_at: string | null;
  auction_number: string | null;
  gem_text: string | null;
  stage_since: string | null;
  checked_at: string | null;
  error: string | null;
};
export type StageChange = { old: string | null; new: string; at: string; daily: boolean };
export type Page<T> = { items: T[]; total: number };

export const CATEGORY: Record<Category, string> = {
  preparing: "Preparing",
  submitted: "Submitted",
  awaiting: "Awaiting Evaluation",
  technical: "Technical Stage",
  financial: "Financial Stage",
  awarded: "Order Awarded",
  cancelled: "Cancelled",
};
/** GeM's stage in the history. "open" is what GeM says when it gave a closed bid more time. */
export const stageName = (stage: string) => (stage === "open" ? "Open for bidding" : (CATEGORY[stage as Category] ?? stage));
