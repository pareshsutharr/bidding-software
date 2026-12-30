"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, SlidersHorizontal, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { AddBids } from "@/components/add-bids";
import { Deadline, Empty, ErrorState, Known, Loading, MockBadge, PageHeader, selectClass, StatusBadge } from "@/components/common";
import { REASONS } from "@/components/flow";
import { Pager } from "@/components/pager";
import { ReasonDialog } from "@/components/reason-dialog";
import { ScoreBadge } from "@/components/score";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { api, errorText } from "@/lib/api";
import { formatBidType, formatMoney, formatNumber, formatStatus } from "@/lib/format";
import type { BidPage } from "@/lib/types";
import { cn } from "@/lib/utils";

const STATUSES = [
  "NEW", "SHORTLISTED", "GO_PENDING", "PREPARING", "RATE_PENDING", "READY_TO_SUBMIT", "SUBMITTED",
  "TECHNICAL_EVALUATION", "FINANCIAL_EVALUATION", "WON", "LOST",
  "FILTERED_OUT", "REJECTED", "MISSED", "DISQUALIFIED", "CANCELLED",
];
const FILTERS = ["q", "status", "closing", "state", "ministry", "bid_type", "priority", "owner", "mock"];
const RARE = ["state", "ministry", "bid_type", "priority", "owner", "mock"];
const PAGE_SIZE = 50;
type Bulk = { action: string; reason?: string; priority?: string | null };

export default function BidsPage() {
  const params = useSearchParams();
  const router = useRouter();
  const client = useQueryClient();
  const can = useCan();
  const search = useRef<HTMLInputElement>(null);
  const typing = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [cursor, setCursor] = useState(-1);
  const [excluding, setExcluding] = useState(false);
  const [more, setMore] = useState(false);

  // Filters live in the address, so a view can be bookmarked, shared and reached with Back.
  const query = params.toString();
  const page = Number(params.get("page") ?? 1);
  const sort = params.get("sort") ?? "closes_at";
  const descending = params.get("descending") === "true";
  const bids = useQuery({
    queryKey: ["bids", query],
    queryFn: () => api<BidPage>(`/bids?page_size=${PAGE_SIZE}&${query}`),
    placeholderData: keepPreviousData,
  });
  const facets = useQuery({
    queryKey: ["facets"],
    queryFn: () => api<{ state: string[]; ministry: string[]; has_mock: boolean }>("/bids/facets"),
    staleTime: 300_000,
  });
  const rows = bids.data?.items ?? [];

  // The words can also change from outside: the search box at the top, Clear or Back. Never while someone is typing here.
  const words = params.get("q") ?? "";
  useEffect(() => {
    if (search.current && document.activeElement !== search.current) search.current.value = words;
  }, [words]);

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(window.location.search);
    if (!("page" in changes)) next.delete("page");
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setSelected(new Set());
    setCursor(-1);
    router.replace(`/bids?${next}`, { scroll: "page" in changes });
  };

  const bulk = useMutation({
    mutationFn: (body: Bulk) => api<{ done: number; skipped: string[] }>("/bids/bulk", { method: "POST", body: { ...body, bid_ids: [...selected] } }),
    onSuccess: ({ done, skipped }) => {
      if (done) toast.success(`${done} ${done === 1 ? "bid" : "bids"} updated.`);
      if (skipped.length) toast.warning(`${skipped.length} skipped. ${skipped.slice(0, 3).join(" ")}`);
      setSelected(new Set());
      setExcluding(false);
      client.invalidateQueries();
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const toggle = (id: number) =>
    setSelected((old) => {
      const next = new Set(old);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (e.metaKey || e.ctrlKey || e.altKey || target.closest("input, select, textarea, [role=dialog], [role=menu]")) return;
      if (e.key === "/") {
        e.preventDefault();
        search.current?.focus();
      } else if (e.key === "j" || e.key === "k") {
        const next = Math.min(rows.length - 1, Math.max(0, cursor + (e.key === "j" ? 1 : -1)));
        setCursor(next);
        document.getElementById(`bid-${rows[next]?.id}`)?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "x" && rows[cursor] && can("work_bids")) {
        toggle(rows[cursor].id);
      } else if (e.key === "o" && rows[cursor]) {
        router.push(`/bids/${rows[cursor].id}`);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const filter = (name: string, label: string, options: [string, string][], all = "All") => (
    <label className="flex flex-col gap-1 text-xs text-muted-foreground max-sm:w-[calc(50%-0.3125rem)]">
      {label}
      <select aria-label={label} className={cn(selectClass, "text-foreground sm:max-w-44")} value={params.get(name) ?? ""} onChange={(e) => update({ [name]: e.target.value })}>
        <option value="">{all}</option>
        {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );

  const heading = (key: string, label: string, right = false) => (
    <th className={cn("px-3 py-3 font-medium", right && "text-right")} aria-sort={sort === key ? (descending ? "descending" : "ascending") : "none"}>
      <button className="inline-flex items-center gap-1 hover:underline" onClick={() => update({ sort: key, descending: sort === key && !descending ? "true" : "" })}>
        {label}
        {sort === key && (descending ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />)}
      </button>
    </th>
  );

  const total = bids.data?.total ?? 0;
  const filtered = FILTERS.some((f) => params.has(f));
  const hidden = RARE.filter((f) => params.has(f)).length;
  const showMore = more || hidden > 0; // a filter that is on is never out of sight
  const allSelected = rows.length > 0 && rows.every((b) => selected.has(b.id));

  return (
    <>
      <PageHeader title="All bids" description="Search every bid in the app. Tick several to decide on them together."><AddBids /></PageHeader>

      <div className="panel mb-3 flex flex-wrap items-end gap-2.5 p-4">
        <label className="flex min-w-56 flex-1 flex-col gap-1 text-xs text-muted-foreground">
          Search
          <Input
            ref={search}
            type="search"
            className="text-foreground"
            defaultValue={words}
            placeholder="Bid number, item, category, buyer or city"
            onChange={(e) => {
              const q = e.target.value;
              clearTimeout(typing.current);
              typing.current = setTimeout(() => update({ q }), 300);
            }}
          />
        </label>
        {filter("status", "Status", STATUSES.map((s) => [s, formatStatus(s)]))}
        {filter("closing", "Deadline", [["24h", "Next 24 hours"], ["72h", "Next 72 hours"], ["7d", "Next 7 days"], ["unknown", "Not known"], ["closed", "Closed"], ["all", "Open and closed"]], "Open")}
        <Button variant="outline" aria-expanded={showMore} onClick={() => setMore(!showMore)} disabled={hidden > 0}><SlidersHorizontal aria-hidden />{showMore ? "Fewer filters" : "More filters"}</Button>
        {filtered && <Button variant="ghost" onClick={() => { clearTimeout(typing.current); update(Object.fromEntries(FILTERS.map((f) => [f, ""]))); }}><X aria-hidden />Clear</Button>}
        {showMore && (
          <div className="flex basis-full flex-wrap items-end gap-2.5 border-t pt-3">
            {filter("state", "State", (facets.data?.state ?? []).map((s) => [s, s]))}
            {filter("ministry", "Ministry", (facets.data?.ministry ?? []).map((s) => [s, s]))}
            {filter("bid_type", "Type", [["product", "Product"], ["service", "Service"], ["boq", "BOQ"], ["unknown", "Not known"]])}
            {filter("priority", "Priority", [["high", "High"], ["medium", "Medium"], ["low", "Low"]])}
            {filter("owner", "Owner", [["me", "Me"], ["none", "No owner"]])}
            {(facets.data?.has_mock || params.has("mock")) && filter("mock", "Data", [["false", "Real only"], ["true", "Mock only"]])}
          </div>
        )}
      </div>

      <div className={cn("mb-2 flex min-h-8 flex-wrap items-center gap-2", selected.size > 0 && "sticky top-18 z-10 rounded-xl border border-indigo-200 bg-accent px-3 py-2 shadow-sm")} aria-live="polite">
        {selected.size > 0 ? (
          <>
            <b>{selected.size} selected</b>
            <Button size="sm" disabled={bulk.isPending} onClick={() => bulk.mutate({ action: "accept" })}>Accept</Button>
            <Button size="sm" variant="outline" disabled={bulk.isPending} onClick={() => setExcluding(true)}>Not for us</Button>
            <Button size="sm" variant="outline" disabled={bulk.isPending} onClick={() => bulk.mutate({ action: "restore" })}>Bring back</Button>
            <Button size="sm" variant="outline" disabled={bulk.isPending} onClick={() => bulk.mutate({ action: "assign_to_me" })}>Assign to me</Button>
            <select aria-label="Set priority" className={selectClass} value="" disabled={bulk.isPending} onChange={(e) => bulk.mutate({ action: "set_priority", priority: e.target.value === "none" ? null : e.target.value })}>
              <option value="" disabled>Set priority…</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
              <option value="none">No priority</option>
            </select>
          </>
        ) : (
          <span className="text-muted-foreground">
            {bids.data ? `${formatNumber(total)} bids` : " "}
          </span>
        )}
      </div>

      {bids.isPending ? <Loading rows={12} /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : rows.length === 0 ? (
        filtered ? <Empty>No bids match these filters.</Empty> : <Empty>There are no open bids yet. Press “Fetch bids” to get them from GeM.</Empty>
      ) : (
        <div className={cn("panel overflow-x-auto", bids.isPlaceholderData && "opacity-60")}>
          <table className="w-full min-w-[1000px] text-left">
            <thead className="table-head">
              <tr>
                {can("work_bids") && (
                  <th className="w-8 px-3 py-3">
                    <Checkbox aria-label="Select all on this page" checked={allSelected} onCheckedChange={() => setSelected(allSelected ? new Set() : new Set(rows.map((b) => b.id)))} />
                  </th>
                )}
                {heading("bid_number", "Bid")}
                <th className="px-3 py-3 font-medium">Buyer and place</th>
                {heading("quantity", "Quantity", true)}
                {heading("estimated_value", "Estimated value", true)}
                {heading("score", "Score")}
                {heading("closes_at", "Deadline")}
                <th className="px-3 py-3 font-medium">Status</th>
                <th className="px-3 py-3 font-medium">Owner</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((bid, index) => (
                <tr key={bid.id} id={`bid-${bid.id}`} className={cn("align-top transition-colors hover:bg-muted/50", selected.has(bid.id) && "bg-accent/60 hover:bg-accent/60", index === cursor && "outline-2 -outline-offset-2 outline-ring")}>
                  {can("work_bids") && (
                    <td className="px-3 py-3"><Checkbox aria-label={`Select ${bid.bid_number}`} checked={selected.has(bid.id)} onCheckedChange={() => toggle(bid.id)} /></td>
                  )}
                  <td className="max-w-md min-w-64 px-3 py-3">
                    <Link href={`/bids/${bid.id}`} className="line-clamp-1 font-medium hover:text-primary hover:underline">{bid.title ?? "Item not known"}</Link>
                    <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                      {bid.bid_number} {bid.is_mock && <MockBadge />} <span>{formatBidType(bid.bid_type)}</span>
                      {bid.changed_since_approval && <b className="text-red-700">Terms changed</b>}
                      {bid.match_reasons.length > 0 && <span className="text-primary">Matched: {bid.match_reasons.join(", ")}</span>}
                    </span>
                  </td>
                  <td className="max-w-56 min-w-40 px-3 py-3"><span className="line-clamp-1" title={bid.ministry ?? undefined}><Known value={bid.organisation ?? bid.ministry} /></span><span className="line-clamp-1 text-xs text-muted-foreground">{[bid.city, bid.state].filter(Boolean).join(", ") || "Place not known"}</span></td>
                  <td className="px-3 py-3 text-right tabular-nums"><Known value={formatNumber(bid.quantity)} /></td>
                  <td className="px-3 py-3 text-right tabular-nums"><Known value={formatMoney(bid.estimated_value)} /></td>
                  <td className="px-3 py-3"><ScoreBadge total={bid.score_total} level={bid.score_level} /></td>
                  <td className="px-3 py-3"><Deadline at={bid.closes_at} /></td>
                  <td className="px-3 py-3"><StatusBadge status={bid.status} />{bid.priority && <span className={cn("mt-1 block text-xs capitalize text-muted-foreground", bid.priority === "high" && "font-medium text-red-700")}>{bid.priority} priority</span>}</td>
                  <td className="px-3 py-3">{bid.owner?.name ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="mt-3 hidden text-xs text-muted-foreground lg:block">Keys: / to search, j and k to move, o to open, x to tick</p>
      <Pager page={page} total={total} size={PAGE_SIZE} onPage={(n) => update({ page: String(n) })} />
      {excluding && (
        <ReasonDialog title={`Not for us: ${selected.size} ${selected.size === 1 ? "bid" : "bids"}`} description="You can bring them back later." quick={REASONS} required pending={bulk.isPending} onConfirm={(reason) => bulk.mutate({ action: "exclude", reason })} onClose={() => setExcluding(false)} />
      )}
    </>
  );
}
