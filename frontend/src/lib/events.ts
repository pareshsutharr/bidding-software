import { formatDateTime, formatMoney, formatNumber, formatStatus } from "./format";

type Details = Record<string, unknown>;
const at = (moment: unknown) => (moment ? ` on ${formatDateTime(String(moment))}` : "");
/** What people decided in the app used before this one. */
function takenOver(d: Details): string {
  const who = d.by ?? "Someone";
  const what = d.to === "FILTERED_OUT" ? `${who} rejected it there${at(d.at)}`
    : d.to === "SUBMITTED" ? `${d.approved_by ?? "Someone"} approved it there${at(d.approved_at)}, and ${who} marked it as submitted${at(d.at)}`
    : "It was filed there as a reverse auction";
  return [`Copied from ${d.app}. ${what}.`, d.kept && "The decision made in this app was kept.", d.filed_under && `Filed there under ${d.filed_under}.`, d.note && `Note there: ${d.note}`].filter(Boolean).join(" ");
}
const PLAIN: Record<string, (d: Details) => string> = {
  "bid.taken_over": takenOver,
  "tender_iq.copied": (d) => `Copied from ${d.app}: ${formatNumber(Number(d.keywords))} new keywords and ${formatNumber(Number(d.tenders))} new bids. ${formatNumber(Number(d.known))} bids were already here`,
  "tender_iq.fetched": (d) => `Fetched from ${d.app}: ${formatNumber(Number(d.tenders))} new bids, ${formatNumber(Number(d.changed))} changed`,
  "bid.document_added": (d) => `PDF added: ${d.filename}`,
  "bid.document_read": () => "Bid PDF read by AI",
  "bid.document_removed": (d) => `PDF removed after everything in it was read: ${d.filename}`,
  "bid.document_scanned": (d) => `Whole bid PDF read (${d.values} details)`,
  "bid.fact_corrected": (d) => (d.value ? `${d.label} set to ${d.value}` : `Correction removed: ${d.label}`),
  "bid.letter_saved": () => "Letter for the buyer's added terms saved",
  "bid.package_made": (d) => `Papers put together, version ${d.version} (${d.pages} pages)`,
  "bid.package_confirmed": (d) => `Papers version ${d.version} confirmed again`,
  "bid.catalogue_ready": (d) => `Our products chosen for ${d.items === 1 ? "the item" : `all ${d.items} items`}`,
  "line.started": (d) => `${d.items} ${d.items === 1 ? "item" : "items"} added from ${d.source === "pdf" ? "the PDF" : d.source === "apify" ? "Fetch bids" : "the title of the bid"}`,
  "line.replaced": (d) => `The PDF was read. Its ${d.items === 1 ? "item" : `${d.items} items`} took the place of the list from Fetch bids`,
  "line.added": (d) => `Item added: ${d.title}`,
  "line.changed": (d) => `Item changed: ${d.title}`,
  "line.removed": (d) => `Item removed: ${d.title}`,
  "line.confirmed": (d) => `${d.title}: ${d.product} confirmed${Array.isArray(d.differences) && d.differences.length ? `, with differences in ${d.differences.join(", ")}` : ""}`,
  "rate.proposed": (d) => `Price version ${d.version} entered: ${formatMoney(String(d.total))}`,
  "rate.approved": (d) => `Price version ${d.version} approved: ${formatMoney(String(d.total))}`,
  "rate.rejected": (d) => `Price version ${d.version} rejected`,
  "rate.override": (d) => `Approved outside the limits: ${Array.isArray(d.outside) ? d.outside.join(", ") : ""}`,
  "submission.recorded": (d) => `Submitted on GeM at ${formatDateTime(String(d.submitted_at))}, reference ${d.reference}, total ${formatMoney(String(d.total))}${Array.isArray(d.not_ready) && d.not_ready.length ? `. Not in order then: ${d.not_ready.join("; ")}` : ""}`,
  "submission.corrected": (d) => {
    const [was, now] = [d.old, d.new] as Record<string, string>[];
    const changed = [
      was.submitted_at !== now.submitted_at && `time ${formatDateTime(was.submitted_at)} → ${formatDateTime(now.submitted_at)}`,
      was.reference !== now.reference && `reference ${was.reference} → ${now.reference}`,
      was.total !== now.total && `total ${formatMoney(was.total)} → ${formatMoney(now.total)}`,
    ].filter(Boolean);
    return `Submission record corrected${changed.length ? `: ${changed.join(", ")}` : ""}`;
  },
  "submission.acknowledgement": (d) => `Acknowledgement ${d.replaced ? "replaced" : "added"}: ${d.filename}`,
  "result.bidders": (d) => `Result saved: ${d.bidders} ${d.bidders === 1 ? "bidder" : "bidders"}${d.rank ? `, we are L${d.rank}` : ""}`,
  "clarification.added": (d) => `Buyer asked: ${d.question} (answer by ${formatDateTime(String(d.due_at))})`,
  "clarification.changed": (d) => `Buyer's question changed: ${d.question} (answer by ${formatDateTime(String(d.due_at))})`,
  "clarification.answered": (d) => `Buyer's question answered: ${d.question}`,
  "clarification.reopened": (d) => `Buyer's question open again: ${d.question}`,
  "cost.changed": () => "Costs or limits changed",
  "cost.settings": () => "Company charges changed",
  "price_sheet.connected": (d) => `${d.kind === "floor" ? "Floor" : "Ceiling"} price sheet connected: ${d.prices} prices`,
  "price_sheet.changed": (d) => `${d.kind === "floor" ? "Floor" : "Ceiling"} price sheet changed: ${d.prices} prices`,
  "catalogue.added": (d) => `Product added: ${d.name}`,
  "catalogue.changed": (d) => `Product changed: ${d.name}`,
  "catalogue.removed": (d) => `Product removed: ${d.name}`,
  "catalogue.cost": (d) => `Purchase price of ${d.name} ${d.purchase ? `set to ${formatMoney(String(d.purchase))}` : "removed"}`,
  "catalogue.imported": (d) => `Products imported: ${d.created} new, ${d.updated} changed, ${d.failed} not read`,
  "past_price.added": (d) => `Past price added: ${d.item}`,
  "past_price.removed": (d) => `Past price removed: ${d.item}`,
  "past_price.imported": (d) => `Past prices imported: ${d.created} new, ${d.failed} not read`,
  "requirement.added": (d) => `Paper needed: ${d.name}`,
  "requirement.changed": (d) => `Needed paper changed: ${d.name}`,
  "requirement.removed": (d) => `No longer on the list of papers: ${d.name}`,
  "requirement.documents": (d) => {
    const papers = Array.isArray(d.documents) ? d.documents : [];
    return papers.length ? `${d.name}: ${papers.join(", ")}` : `${d.name}: no paper chosen`;
  },
  "document.added": (d) => `Paper added: ${d.title}`,
  "document.changed": (d) => `Paper details changed: ${d.title}`,
  "document.new_version": (d) => `New copy ${d.version} of ${d.title}`,
  "document.verified": (d) => `Paper verified: ${d.title}`,
  "document.unverified": (d) => `Verification removed: ${d.title}`,
  "document.removed": (d) => `Paper removed: ${d.title}`,
  "user.locked": (d) => `Login of ${d.email} locked for a few minutes after ${d.wrong_code ? "the right password and too many wrong phone codes" : "too many wrong passwords"} (from ${d.address})`,
  "user.phone_code_on": () => "Phone code set up for their own login",
  "user.phone_code_off": () => "Phone code turned off for their own login",
  "user.recovery_codes_new": () => "New recovery codes made for their own login",
  "user.recovery_code_used": (d) => `Logged in with a recovery code, ${d.left} left`,
  "user.phone_code_rule": (d) => `Phone code at login now needed for: ${{ nobody: "nobody", deciders: "managers and admins", everyone: "everyone" }[String(d.new)]}`,
  "alerts.tested": () => "Test email sent",
  "letterhead.changed": () => "Letterhead changed",
  "ai_mode.changed": (d) => [d.ai_mode !== undefined && `AI mode turned ${d.ai_mode ? "on" : "off"}`, d.ai_reads_per_day !== undefined && `AI limit: ${formatNumber(Number(d.ai_reads_per_day))} readings a day`, d.ai_usd_per_month !== undefined && `AI limit: US$ ${d.ai_usd_per_month} a month`].filter(Boolean).join(". "),
  "gem.list_saved": (d) => `Page ${formatNumber(Number(d.page))} of “${d.keyword}” came in from GeM's list: ${formatNumber(Number(d.created ?? 0))} new bids, ${formatNumber(Number(d.updated ?? 0))} changed`,
  "gem.fetch_started": (d) => `Fetching bids started for ${formatNumber(Number(d.keywords))} ${Number(d.keywords) === 1 ? "keyword" : "keywords"}`,
  "gem.fetch_ended": (d) => `Fetching bids ${d.state}: ${formatNumber(Number(d.created ?? 0))} new bids, ${formatNumber(Number(d.updated ?? 0))} changed${d.message ? `. ${d.message}` : ""}`,
  "gem.limits_changed": (d) => `Fetching bids turned ${d.enabled ? "on" : "off"}, limits US$ ${d.daily_limit_usd} a day and US$ ${d.monthly_limit_usd} a month`,
  "gem.fetch_changed": (d) => `Getting bids from GeM turned ${d.enabled ? "on" : "off"}, ${formatNumber(Number(d.daily_limit))} requests a day at most`,
};

/** One plain sentence for a history entry. */
export function describeEvent({ action, details }: { action: string; details: Record<string, unknown> }): string {
  if (action === "bid.assigned") return details.to_name ? `Assigned to ${details.to_name}` : "Owner removed";
  if (action === "bid.priority") return details.to ? `Priority set to ${details.to}` : "Priority removed";
  if (action === "bid.changed") return `Details changed (version ${details.version})`;
  const plain = PLAIN[action];
  if (plain) return plain(details);
  if (action.startsWith("keyword.")) return `Keyword ${action.slice(8)}: ${details.text}`;
  if (action === "scoring.changed") return "Company profile or scoring criteria changed";
  if (action.startsWith("bid.") && typeof details.to === "string") return `${formatStatus(String(details.from))} → ${formatStatus(details.to)}`;
  return formatStatus(action.replace(".", "_"));
}
