"use client";

import { useQuery } from "@tanstack/react-query";
import { Columns3, List } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Deadline, Empty, ErrorState, Known, Loading, MockBadge, PageHeader, StatusBadge } from "@/components/common";
import { ScoreBadge } from "@/components/score";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { BidPage, BidRow } from "@/lib/types";

const COLUMNS: [string, string, string[]][] = [
  ["Accepted", "bg-green-600", ["SHORTLISTED", "GO_PENDING"]],
  ["Preparing", "bg-indigo-600", ["PREPARING"]],
  ["Rate", "bg-amber-500", ["RATE_PENDING", "READY_TO_SUBMIT"]],
  ["Submitted", "bg-teal-600", ["SUBMITTED", "TECHNICAL_EVALUATION", "FINANCIAL_EVALUATION"]],
  ["Finished", "bg-slate-500", ["WON", "LOST", "MISSED", "DISQUALIFIED"]],
];
const SIZE = 50;

function useColumn(statuses: string[]) {
  const query = `view=mine&closing=all&page_size=${SIZE}&${statuses.map((s) => `status=${s}`).join("&")}`;
  return useQuery({ queryKey: ["bids", "mine", query], queryFn: () => api<BidPage>(`/bids?${query}`) });
}

function Card({ bid }: { bid: BidRow }) {
  return (
    <li className="panel space-y-2 p-3.5 transition-shadow hover:shadow-md">
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">{bid.bid_number} {bid.is_mock && <MockBadge />}</p>
      <Link href={`/bids/${bid.id}`} className="line-clamp-2 font-medium hover:text-primary hover:underline">{bid.title ?? "Item not known"}</Link>
      <p className="truncate text-xs text-muted-foreground">{bid.organisation ?? bid.ministry ?? "Buyer not known"}</p>
      <div className="flex flex-wrap gap-1.5"><ScoreBadge total={bid.score_total} level={bid.score_level} /><StatusBadge status={bid.status} /></div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 border-t pt-2 text-xs"><dt className="text-muted-foreground">Quantity</dt><dd><Known value={formatNumber(bid.quantity)} /></dd><dt className="text-muted-foreground">Value</dt><dd><Known value={formatMoney(bid.estimated_value)} /></dd></dl>
      <Deadline at={bid.closes_at} className="text-xs" />
    </li>
  );
}

function Column({ name, dot, statuses }: { name: string; dot: string; statuses: string[] }) {
  const bids = useColumn(statuses);
  return (
    <section aria-label={name} className="flex w-72 shrink-0 flex-col rounded-xl border bg-muted/70 xl:w-auto xl:min-w-0 xl:flex-1">
      <h2 className="flex items-center gap-2 border-b px-3.5 py-3 font-semibold"><span aria-hidden className={`size-2 rounded-full ${dot}`} />{name}<span className="ml-auto min-w-6 rounded-full border bg-card px-1.5 text-center text-xs leading-5 font-medium text-muted-foreground tabular-nums">{bids.data ? formatNumber(bids.data.total) : "…"}</span></h2>
      <div className="p-2 xl:max-h-[calc(100dvh-16rem)] xl:min-h-64 xl:overflow-y-auto">
        {bids.isPending ? <Loading rows={3} /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : bids.data.total === 0 ? <p className="px-3 py-8 text-center text-muted-foreground">No tenders</p> : (
          <ul className="space-y-2">{bids.data.items.map((b) => <Card key={b.id} bid={b} />)}</ul>
        )}
        {bids.data && bids.data.total > SIZE && <Link href={`/bids?closing=all&status=${statuses[0]}`} className="block p-2 text-primary underline">Showing {SIZE}. Open the full list</Link>}
      </div>
    </section>
  );
}

function Table() {
  const bids = useColumn([]);
  if (bids.isPending) return <Loading />;
  if (bids.isError) return <ErrorState error={bids.error} retry={bids.refetch} />;
  if (bids.data.total === 0) return <Empty href="/inbox" action="Open the Tender Inbox">You have not accepted any tenders yet.</Empty>;
  return (
    <div className="panel overflow-x-auto">
      <table className="w-full min-w-[800px] text-left">
        <thead className="table-head"><tr>{["Tender", "Score", "Status", "Deadline", "Owner"].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr></thead>
        <tbody className="divide-y">
          {bids.data.items.map((b) => (
            <tr key={b.id} className="align-top transition-colors hover:bg-muted/40">
              <td className="max-w-md px-4 py-3"><Link href={`/bids/${b.id}`} className="line-clamp-1 font-medium hover:text-primary hover:underline">{b.title ?? "Item not known"}</Link><span className="text-xs text-muted-foreground">{b.bid_number} · {b.organisation ?? "Buyer not known"}</span></td>
              <td className="px-4 py-3"><ScoreBadge total={b.score_total} level={b.score_level} /></td>
              <td className="px-4 py-3"><StatusBadge status={b.status} /></td>
              <td className="px-4 py-3"><Deadline at={b.closes_at} /></td>
              <td className="px-4 py-3">{b.owner?.name ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {bids.data.total > SIZE && <p className="border-t px-4 py-3 text-muted-foreground">Showing the {SIZE} closest deadlines of {formatNumber(bids.data.total)}.</p>}
    </div>
  );
}

export default function MyTendersPage() {
  const [view, setView] = useState("board");
  return (
    <Tabs value={view} onValueChange={(v) => setView(String(v))}>
      <PageHeader title="My Tenders" description="Tenders you accepted, and how far each one has got. Open a tender to move it to the next step.">
        <TabsList aria-label="View"><TabsTrigger value="board"><Columns3 /> Board</TabsTrigger><TabsTrigger value="table"><List /> Table</TabsTrigger></TabsList>
      </PageHeader>
      <TabsContent value="board"><div className="flex gap-3 overflow-x-auto pb-2">{COLUMNS.map(([name, dot, statuses]) => <Column key={name} name={name} dot={dot} statuses={statuses} />)}</div></TabsContent>
      <TabsContent value="table"><Table /></TabsContent>
    </Tabs>
  );
}
