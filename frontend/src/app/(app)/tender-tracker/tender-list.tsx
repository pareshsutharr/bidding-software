"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Chip, Empty, ErrorState, Known, Loading, MockBadge, StatusBadge, type Tone, useMinute } from "@/components/common";
import { Pager } from "@/components/pager";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatBidDate, formatDateTime, timeAgo } from "@/lib/format";
import { CATEGORY, type Category, type Page, type StageChange, stageName, type TrackedBid } from "@/lib/tracker";
import { cn } from "@/lib/utils";

const SIZE = 25;
const TONES: Record<Category, Tone> = { preparing: "slate", submitted: "indigo", awaiting: "amber", technical: "sky", financial: "sky", awarded: "green", cancelled: "red" };

export function TenderList({ show, onAll }: { show: Category | "participated" | null; onAll: () => void }) {
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const filter = show === "participated" ? "&participated=true" : show ? `&category=${show}` : "";
  const bids = useQuery({
    queryKey: ["tracker", "bids", filter, page],
    queryFn: () => api<Page<TrackedBid>>(`/tender-tracker/bids?page=${page}&page_size=${SIZE}${filter}`),
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  });
  if (bids.isPending) return <Loading />;
  if (bids.isError) return <ErrorState error={bids.error} retry={bids.refetch} />;
  const name = show === "participated" ? "Total Participated" : show && CATEGORY[show];
  return (
    <>
      {name && <p className="mb-3 flex flex-wrap items-center gap-2 text-muted-foreground">Only: <Chip>{name}</Chip><Button size="xs" variant="outline" onClick={onAll}>Show all</Button></p>}
      {bids.data.items.length === 0 ? (
        name ? <Empty>No bid is at this point now.</Empty> : <Empty href="/inbox" action="Find bids">No bids yet. A bid comes here when you accept it, and is followed on GeM after you record that you submitted it.</Empty>
      ) : (
        <ul className="panel divide-y overflow-hidden">
          {bids.data.items.map((b) => <Row key={b.id} b={b} open={open === b.id} onToggle={() => setOpen(open === b.id ? null : b.id)} />)}
        </ul>
      )}
      <Pager page={page} total={bids.data.total} size={SIZE} onPage={(p) => { setPage(p); setOpen(null); }} />
    </>
  );
}

function Row({ b, open, onToggle }: { b: TrackedBid; open: boolean; onToggle: () => void }) {
  const now = useMinute() * 60_000;
  return (
    <li>
      <div className="grid gap-x-5 gap-y-2 px-5 py-4 md:grid-cols-[minmax(0,1fr)_11rem_11rem_auto] md:items-center">
        <div className="min-w-0">
          <Link href={`/bids/${b.id}`} className="line-clamp-2 font-medium hover:text-primary hover:underline"><Known value={b.title} /></Link>
          <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} {b.buyer}</p>
          {b.auction_number && <p className="text-xs text-muted-foreground">Went on as reverse auction {b.auction_number}</p>}
        </div>
        <Chip dot tone={TONES[b.category]}>{CATEGORY[b.category]}</Chip>
        <div className="text-xs text-muted-foreground">
          <span className="block">{b.closes_at && new Date(b.closes_at).getTime() <= now ? "Closed" : "Closes"} {formatBidDate(b.closes_at)}</span>
          {b.submitted_at && <span className="block" title={b.checked_at ? formatDateTime(b.checked_at) : undefined}>{b.checked_at ? `Checked ${timeAgo(b.checked_at, now)}` : "Not checked on GeM yet"}</span>}
        </div>
        <Button size="sm" variant="ghost" aria-expanded={open} aria-label={`History of ${b.bid_number}`} onClick={onToggle}>History<ChevronDown aria-hidden className={cn("transition-transform", open && "rotate-180")} /></Button>
      </div>
      {b.error && <p className="px-5 pb-3 text-xs text-amber-800">The last check did not work: {b.error}</p>}
      {open && <History b={b} />}
    </li>
  );
}

function History({ b }: { b: TrackedBid }) {
  const history = useQuery({ queryKey: ["tracker", "history", b.id], queryFn: () => api<StageChange[]>(`/tender-tracker/bids/${b.id}/history`) });
  return (
    <div className="space-y-3 border-t bg-muted/30 px-5 py-4">
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">In this app: <StatusBadge status={b.status} />{b.gem_text && <span>GeM says: {b.gem_text}</span>}</p>
      {history.isPending ? <Loading rows={1} /> : history.isError ? <ErrorState error={history.error} retry={history.refetch} /> : (
        <ol className="space-y-1.5">
          {history.data.map((h, i) => (
            <li key={i}>{h.old ? <>{stageName(h.old)} → <b className="font-medium">{stageName(h.new)}</b></> : <>First seen as <b className="font-medium">{stageName(h.new)}</b></>}<span className="block text-xs text-muted-foreground">{formatDateTime(h.at)}, {h.daily ? "daily update" : "Update Status"}</span></li>
          ))}
          {b.submitted_at && <li>Submitted<span className="block text-xs text-muted-foreground">{formatDateTime(b.submitted_at)}</span></li>}
          {!b.submitted_at && history.data.length === 0 && <li className="text-muted-foreground">Not submitted yet, so there is nothing to follow on GeM.</li>}
        </ol>
      )}
      {b.category === "awarded" && b.status !== "WON" && b.status !== "LOST" && <p className="text-xs text-amber-800">GeM does not say here who got the order. <Link className="font-medium underline underline-offset-4" href={`/bids/${b.id}`}>Open the bid</Link> to record whether you won.</p>}
    </div>
  );
}
