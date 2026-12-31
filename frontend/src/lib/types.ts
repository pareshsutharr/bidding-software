export type Person = { id: number; name: string };

export type Me = {
  id: number;
  name: string;
  email: string;
  roles: string[];
  permissions: string[];
  phone_code: boolean;
  phone_code_missing: boolean;
};

// Quantities and money arrive as text so that no precision is lost. Never convert them to numbers.
export type BidRow = {
  id: number;
  bid_number: string;
  title: string | null;
  category: string | null;
  ministry: string | null;
  organisation: string | null;
  state: string | null;
  city: string | null;
  quantity: string | null;
  estimated_value: string | null;
  bid_type: string | null;
  closes_at: string | null;
  status: string;
  priority: string | null;
  owner: Person | null;
  changed_since_approval: boolean;
  is_mock: boolean;
  score_total: number | null;
  score_level: string | null;
  match_reasons: string[];
  only_our_products: boolean;
  decision_reason: string | null;
};

export type BidPage = { items: BidRow[]; total: number; page: number; page_size: number };

export type BidAction = {
  action: string;
  label: string;
  to_status: string;
  reason_required: boolean;
  blocked_reason: string | null;
  form: string | null;
};

export type Change = { old: string | boolean | null; new: string | boolean | null };

export type BidDetail = BidRow & {
  department: string | null;
  emd_amount: string | null;
  reverse_auction: boolean | null;
  published_at: string | null;
  version_no: number;
  created_at: string;
  updated_at: string;
  actions: BidAction[];
  documents: { file_id: number; filename: string; size_bytes: number; sha256: string; created_at: string; removed_at: string | null }[]; // removed_at: only what was read is kept
  versions: {
    version_no: number;
    changes: Record<string, Change>;
    is_material: boolean;
    source: string;
    reason: string | null;
    created_by: string | null;
    created_at: string;
  }[];
};

export type AuditEvent = {
  action: string;
  actor: string | null;
  reason: string | null;
  details: Record<string, unknown>;
  created_at: string;
};

/** What came out of a bid PDF when the app read it by itself, or why nothing did. */
export type Scan = { pages: number; details: number; items: number; papers: number; terms: number; atc_file: boolean; warnings: string[]; at: string };
export type ScanResult = Scan | { problem: string };

export type Upload = {
  id: number;
  filename: string;
  kind: "bid_pdf" | "bid_list";
  status: "queued" | "processing" | "needs_bid_number" | "done" | "failed" | "dismissed";
  error: string | null;
  result: {
    outcome?: string;
    bid_number?: string;
    created?: number;
    updated?: number;
    unchanged?: number;
    failed?: number;
    errors?: string[];
    scan?: ScanResult;
  };
  reading: "queued" | "running" | "succeeded" | "failed" | null; // null when AI does not read it
  reading_problem: string | null;
  ocr: "waiting" | "done" | "failed" | null; // only for a PDF whose pages are a scan
  ocr_number: string | null; // the bid number that OCR saw, to be checked
  bid_id: number | null;
  created_at: string;
};

/** Where a bid stands, for the five steps every bid goes through. */
export type StepKey = "check" | "papers" | "price" | "submit" | "result";
export type Step = { key: StepKey; state: "done" | "now" | "wait" | "later"; note: string };
/** The one thing a bid needs now. With `action` one press does it; without, the button opens `tab`. */
export type Next = {
  title: string;
  detail: string;
  button: string | null;
  action: "accept" | "papers" | "products" | "request_rate" | null;
  tab: string | null;
  link: string | null; // a page of GeM
  waiting: "manager" | "buyer" | "app" | null; // nothing to do for this person
};
export type Flow = { steps: Step[]; next: Next | null };
export type WorkItem = Flow & { bid: BidRow };
export type Work = { items: WorkItem[]; total: number };
export type Task = { title: string; detail: string; link: string };
export type Home = { new: number; added_today: number; in_work: number; with_buyer: number; won: number; best: BidRow[]; tasks: Task[] };

export type User = { id: number; name: string; email: string; roles: string[]; is_active: boolean; phone_code: boolean };

export type BackupReport = { id: number; ok: boolean; message: string | null; filename: string | null; size_bytes: number | null; new_files: number | null; created_at: string };
export type BackupStatus = { state: "never" | "ok" | "failed" | "late"; warning: string | null; warn_hours: number; last_good: BackupReport | null; reports: BackupReport[] };

export type Run = {
  id: number;
  status: string;
  attempt: number;
  created_count: number;
  updated_count: number;
  unchanged_count: number;
  failed_count: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
};

export type Source = {
  id: number;
  kind: string;
  name: string;
  enabled: boolean;
  interval_minutes: number | null;
  last_success_at: string | null;
  sync_waiting: boolean;
  runs: Run[];
};

/** Bid PDFs that come in from this computer's Downloads folder by themselves. */
export type GemDownloads = { connected: boolean; enabled: boolean; by: string | null; taken: number; last_at: string | null; problem: string | null };

/** One press of "Fetch bids": the one that is running, or the last one. */
export type Fetch = {
  state: "running" | "stopped" | "finished";
  keyword: string | null; // the one being fetched, or where it stopped
  position: number;
  of: number;
  counts: { created: number; updated: number; unchanged: number; left_out: number; failed: number };
  message: string;
  notes: string[];
  at: string;
};

export type FetchStatus = { ready: boolean; problem: string | null; keywords: number; left_today: string; daily: boolean; daily_problem: string | null; fetch: Fetch | null };

/** The admin's limits for "Fetch bids". Money is in US dollars. */
export type ApifySettings = {
  connected: boolean;
  enabled: boolean;
  daily_limit_usd: string;
  monthly_limit_usd: string;
  spent_today: string;
  spent_month: string;
  runs: { id: number; status: string; error: string | null; cost_usd: string | null; max_charge_usd: string | null; started_at: string }[];
};

export type Intake = {
  last_added: string | null;
  last_pdf: string | null; // the newest bid PDF brought from GeM
  readings_left: number | null; // null when the AI reader is not set up
  ai_mode: boolean;
  waiting: number; // documents that wait for this reason
  wait: Wait | null;
};
/** Why no document is read at the moment, and how it goes on by itself. */
export type Wait = { cause: "computer" | "key" | "month" | "day" | "claude"; why: string; then: string };

export type FactKind = "money" | "number" | "percent" | "text" | "yes_no" | "date";
export type FactValue = { source: string; value: string | boolean; page: number | null; quote: string | null; checked: boolean | null; file_id: number | null };
export type Fact = {
  key: string;
  section: string;
  label: string;
  kind: FactKind;
  values: FactValue[]; // the first one is in use, if in_use is true
  in_use: boolean;
  on_bid: boolean; // changed with Edit details, not here
  differs: boolean;
};
export type SourceDetails = {
  document_read_at: string | null;
  document_url: string | null;
  facts: Fact[];
  more: { label: string; value: string; page: number }[] | null;
  terms: { text: string; page: number | null }[] | null;
  links: { url: string; page: number | null; label?: string | null }[] | null;
  boq: (Record<"number" | "title" | "description" | "quantity" | "unit" | "consignee" | "delivery_days", string | null> & { specs?: Spec[] })[] | null;
  boq_error: string | null;
  results: {
    stage: string | null;
    sellers: { name: string | null; rank: string | null; offer: string | null; status: string | null }[];
    l1: { name: string | null; offer: string | null }[];
  } | null;
};

export type Keyword = { id: number; text: string; category: string | null; match: "contains" | "exact"; exclude: string[]; enabled: boolean; bids: number };
export type KeywordList = { items: Keyword[]; scoring_pending: boolean };
export type Profile = {
  product_lines: string[];
  states: string[];
  yearly_turnover: string | null;
  experience_years: number | null;
  has_oem_authorisation: boolean | null;
  is_mse: boolean | null;
  max_emd: string | null;
  min_delivery_days: number | null;
};
export type Scoring = {
  profile: Profile;
  weights: Record<"keyword" | "category" | "location" | "turnover" | "experience" | "eligibility" | "delivery" | "emd", number>;
};
export type BidScore = {
  total: number;
  level: string;
  lines: { key: string; name: string; result: "yes" | "partly" | "no" | "unknown"; points: number; weight: number; note: string }[];
  computed_at: string;
};
export type LogEvent = AuditEvent & { id: number; bid_id: number | null; bid_number: string | null };

export type DocumentType = { key: string; label: string; category: string };
export type Expiry = "valid" | "soon" | "expired" | "none" | "unknown";
/** What the app found by itself about the expiry of a paper. `on` is null when the paper says that it does not expire. */
export type FoundDate = { on: string | null; page: number; quote: string; ocr: boolean };
export type CompanyDocument = {
  id: number;
  bid_id: number | null;
  title: string;
  doc_type: string;
  type_label: string;
  category: string;
  state: string | null;
  expires_on: string | null;
  no_expiry: boolean;
  expiry: Expiry;
  version_no: number;
  verified_at: string | null;
  verified_by: string | null;
  used_by: number;
  created_at: string;
  versions: { version_no: number; filename: string; pages: number; size_bytes: number; created_at: string }[];
  look: { found: FoundDate[]; unclear: number[]; problem: string | null } | null; // null: this copy was not looked into yet
};
export type AddedDocuments = { added: CompanyDocument[]; rejected: { filename: string; error: string }[] };

export type Paper = { id: number; title: string; version_no: number; expiry: Expiry; expires_on: string | null; verified: boolean; this_bid_only: boolean };
export type RequirementStatus = "available" | "confirm" | "expired" | "missing" | "not_needed";
export type Requirement = {
  id: number;
  name: string;
  doc_type: string;
  type_label: string;
  section: string;
  mandatory: boolean;
  source: string;
  file_id: number | null;
  page: number | null;
  quote: string | null;
  quote_found: boolean | null;
  not_needed_reason: string | null;
  status: RequirementStatus;
  note: string;
  documents: Paper[];
  suggestion: Paper | null;
  sure: boolean; // the suggestion is of the same kind and in date, so one look is enough
};
export type BidRequirements = {
  bid_id: number;
  bid_number: string;
  title: string | null;
  organisation: string | null;
  status: string;
  closes_at: string | null;
  is_mock: boolean;
  done: number;
  total: number;
  items: Requirement[];
};
export type RequirementPage = { items: BidRequirements[]; total: number; without_list: number };
/** Compulsory documents of the bids we are working on. `packages` counts bids of any stage. */
export type MissingSummary = Record<"total" | "required" | "available" | "missing" | "awaiting" | "packages", number> & { kinds: { doc_type: string; type_label: string; tenders: number }[] };

export type Read = {
  id: number;
  file_id: number;
  status: "queued" | "running" | "succeeded" | "failed";
  error: string | null;
  model: string | null;
  pages: number | null;
  cost_usd: string | null;
  created_at: string;
  finished_at: string | null;
};
export type Reads = { items: Read[]; scans: Record<string, Scan>; available: boolean; is_mock: boolean; ai_mode: boolean; left_today: number; wait: Wait | null };

/** The words of the scanned pages of one file, read by OCR. */
export type ScannedFile = { file_id: number; filename: string; waiting: boolean; problem: string | null; pages: { page: number; text: string; clear: boolean }[]; specs: (Spec & { page: number })[] };

export type Letter = { title: string; body: string; saved: boolean; has_letterhead: boolean; terms: number };
export type Letterhead = { name: string; address: string; contact: string; gstin: string; has_logo: boolean };

export type Package = {
  id: number;
  bid_id: number;
  version_no: number;
  pages: number;
  document_count: number;
  sections: { name: string; file_id: number; filename: string; pages: number; size_bytes: number; documents: { title: string; version_no: number; pages: number }[] }[];
  created_by: string;
  created_at: string;
  current: boolean;
};
export type BidPackages = { ready: boolean; required: number; done: number; open: string[]; items: Package[] };

export type Report = Record<"added" | "accepted" | "turned_down" | "approved" | "submitted" | "won" | "lost" | "disqualified" | "missed" | "won_value_unknown", number> & {
  won_value: string | null;
  reasons: { reason: string; tenders: number }[];
  people: { name: string; open: number; due_soon: number; waiting: number; submitted: number; won: number }[];
};
export type AiMode = {
  on: boolean;
  per_day: number;
  usd_per_month: string;
  ready: boolean;
  is_mock: boolean;
  model: string | null;
  today: number;
  month: number;
  month_usd: string;
  would_read: number; // documents it would start with if it was turned on now
  wait: Wait | null;
  documents: { id: number; bid_id: number; bid_number: string; filename: string; status: "queued" | "running" | "failed"; why: string | null; asked_at: string }[];
};

export type Spec = { name: string; value: string };
export type CatalogueItem = {
  id: number;
  code: string;
  name: string;
  category: string | null;
  brand: string | null;
  model: string | null;
  gem_id: string | null;
  unit: string | null;
  gst_percent: string | null;
  specs: Spec[];
  updated_at: string;
};
export type CataloguePage = { items: CatalogueItem[]; total: number; in_catalogue: number };
export type ImportResult = { created: number; updated: number; unchanged: number; failed: number; errors: string[]; prices_ignored: boolean };

export type MatchResult = "meets" | "exceeds" | "deviates" | "unknown";
export type Compared = { name: string; required: string; offered: string | null; result: MatchResult; why: string; suggested?: MatchResult | null };
export type Comparison = { item: CatalogueItem; fingerprint: string; rows: Compared[] };
export type Suggestion = { item: CatalogueItem; why: string };
export type BidLine = {
  id: number;
  title: string;
  description: string | null;
  quantity: string | null;
  unit: string | null;
  specs: Spec[];
  source: string;
  gst_percent: string | null;
  state: "open" | "changed" | "confirmed";
  item: CatalogueItem | null;
  comparison: Compared[] | null;
  note: string | null;
  confirmed_by: string | null;
  confirmed_at: string | null;
};
export type BidLines = { lines: BidLine[]; editable: boolean; ready: boolean; listed: number; listed_in: "pdf" | "apify" | null; unread_pdf: string | null; warnings: string[] };

export type RateVersion = {
  id: number;
  version_no: number;
  lines: { line_id: number; title: string; product: string | null; quantity: string; unit: string | null; rate: string; amount: string }[];
  total: string;
  note: string | null;
  created_by: string;
  created_at: string;
  decision: "approved" | "rejected" | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
};
export type BidRates = {
  lines: { id: number; title: string; product: string | null; quantity: string | null; unit: string | null; differences: string[] }[];
  versions: RateVersion[];
  approved: boolean;
  blocked: string | null;
  outdated: boolean;
  above_estimate: boolean;
};
export type CostPart = "purchase" | "freight" | "installation" | "warranty" | "other";
export type LineCost = Record<CostPart | "floor_rate" | "ceiling_rate", string | null> & {
  line_id: number;
  title: string;
  quantity: string | null;
  unit: string | null;
  gst_percent: string | null;
  catalogue_purchase: string | null;
};
export type Figures = Record<"total" | "before_gst" | "goods" | "overhead" | "finance" | "portal" | "cost" | "margin", string> & { margin_percent: string | null };
export type BidCosts = {
  lines: LineCost[];
  emd_paid: string | null;
  epbg_percent: string | null;
  bid_emd: string | null;
  bid_epbg_percent: string | null;
  missing: string[];
  at_floor: Figures | null;
  at_ceiling: Figures | null;
  at_latest: Figures | null;
  outside_limits: string[];
};
export type AuctionSheet = { steps: { total: string; margin: string; margin_percent: string | null; is_minimum: boolean }[]; missing: string[] };
export type CostSettings = Record<"overhead_percent" | "finance_percent" | "portal_percent" | "portal_free_up_to" | "portal_maximum", string | null> & { emd_days: number | null; epbg_days: number | null };
export type PastPrice = {
  id: number;
  item_name: string;
  category: string | null;
  organisation: string | null;
  state: string | null;
  bid_number: string | null;
  quantity: string;
  our_rate: string | null;
  l1_rate: string | null;
  decided_on: string;
};
export type PastPage = { items: PastPrice[]; total: number };
export type PriceHistory = { items: (PastPrice & { gap_percent: string | null })[]; samples: number; needed: number; low: string | null; middle: string | null; high: string | null };

/** One of the two Google Sheets with prices. Managers only. */
export type PriceSheet = { kind: "floor" | "ceiling"; link: string | null; prices: number; groups: { name: string; prices: number }[]; unread: number; read_at: string | null; checked_at: string | null; error: string | null };
export type FloorChoice = { id: number; name: string; facts: string; rate: string | null; slab: string | null; differs: string[]; extra_percent: string | null; extra_when: string | null; checked_on: string | null };
export type MarketResult = { id: number; bid_number: string; category: string | null; summary: string | null; organisation: string | null; quantity: string; rate: string; ended_on: string | null };
export type LinePriceHelp = {
  line_id: number;
  floor: { choices: FloorChoice[]; picked: number | null; unsure: string[] } | null;
  ceiling: { rows: MarketResult[]; samples: number; same: string[]; low: string | null; middle: string | null; high: string | null; wide: boolean } | null;
};
export type PriceHelp = { floor: boolean; ceiling: boolean; guarantee: boolean | null; lines: LinePriceHelp[] };

export type SubmissionRecord = {
  submitted_at: string;
  reference: string;
  total: string;
  approved_total: string;
  note: string | null;
  package_version: number | null;
  rate_version: number;
  not_ready: string[];
  acknowledgement: string | null;
  recorded_by: string;
  recorded_at: string;
};
export type SubmitScreen = {
  checks: { tab: string | null; label: string; ok: boolean }[];
  blocked: string | null;
  package: BidPackages["items"][number] | null;
  products: { title: string; product: string | null; code: string | null; gem_id: string | null; quantity: string | null; unit: string | null; rate: string | null; amount: string | null; differences: string[] }[];
  total: string | null;
  record: SubmissionRecord | null;
  elsewhere: { app: string; by: string | null; at: string } | null;
};
export type Bidder = { name: string; is_us: boolean; qualified: boolean | null; total: string | null; rank: number | null };
export type Clarification = { id: number; question: string; due_at: string; answered_at: string | null; answer: string | null };
export type BidResult = {
  qualified: boolean | null;
  technical_on: string | null;
  technical_reason: string | null;
  technical_note: string | null;
  outcome: "won" | "lost" | null;
  result_on: string | null;
  loss_reason: string | null;
  result_note: string | null;
  order_value: string | null;
  submitted_total: string | null;
  bidders: Bidder[];
  our_rank: number | null;
  gap_percent: string | null;
  warnings: string[];
  clarifications: Clarification[];
  disqualified_reasons: Record<string, string>;
  loss_reasons: Record<string, string>;
};
export type SubmissionRow = {
  bid_id: number;
  bid_number: string;
  title: string | null;
  organisation: string | null;
  status: string;
  closes_at: string | null;
  is_mock: boolean;
  submitted_at: string | null;
  marked_at: string | null;
  reference: string | null;
  total: string | null;
  has_acknowledgement: boolean;
  question_due: string | null;
  decided_on: string | null;
  reason: string | null;
  our_rank: number | null;
  gap_percent: string | null;
};
export type Stage = "ready" | "waiting" | "finished";
export type SubmissionPage = { items: SubmissionRow[]; total: number; counts: Record<Stage, number> };
export type Deadlines = { items: { bid_id: number; bid_number: string; title: string | null; is_mock: boolean; kind: "submit" | "clarification"; due_at: string; owner: string | null }[]; total: number };
export type WinRate = { name: string | null; won: number; finished: number; percent: number | null };
export type Analytics = {
  funnel: [string, number][];
  needed: number;
  overall: WinRate;
  by_category: WinRate[];
  by_buyer: WinRate[];
  loss_reasons: { reason: string; tenders: number }[];
  disqualified_reasons: { reason: string; tenders: number }[];
  gap_percent: string | null;
  gap_bids: number;
  gap_unknown: number;
};
