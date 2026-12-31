"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { FactGrid, Known, Section, selectClass } from "@/components/common";
import { useCan } from "@/components/me";
import { MatchReasons } from "@/components/score";
import { ScoreLines } from "@/components/score-lines";
import { api, errorText } from "@/lib/api";
import { formatBidDate, formatBidType, formatMoney, formatNumber } from "@/lib/format";
import type { BidDetail, Person } from "@/lib/types";
import { Details } from "./details";
import { BidPdfs } from "./reader";

/** Everything that helps to say yes or no to a bid. */
export function CheckStep({ bid: b, onSaved }: { bid: BidDetail; onSaved: (bid: BidDetail) => void }) {
  const facts: [string, string | null][] = [
    ["Quantity", formatNumber(b.quantity)],
    ["Estimated value", formatMoney(b.estimated_value)],
    ["EMD", formatMoney(b.emd_amount)],
    ["Closing time", formatBidDate(b.closes_at)],
    ["Place", [b.city, b.state].filter(Boolean).join(", ") || null],
    ["Bid type", formatBidType(b.bid_type)],
    ["Reverse auction", b.reverse_auction === null ? null : b.reverse_auction ? "Yes" : "No"],
    ["Category", b.category],
    ["Published", formatBidDate(b.published_at)],
    ["Organisation", b.organisation],
    ["Department", b.department],
    ["Ministry", b.ministry],
  ];
  return (
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="min-w-0 space-y-5">
        <Section title="The bid at a glance" label="Bid information">
          <FactGrid inside className="grid-cols-2 lg:grid-cols-3" facts={facts.map(([label, value]) => [label, <Known key={label} value={value} />])} />
        </Section>
        <Details id={String(b.id)} hasPdf={b.documents.length > 0} />
        <BidPdfs bid={b} />
      </div>
      <div className="min-w-0 space-y-5">
        <Section id="part-score" title="Why this score" label="Score" description={b.score_total === null ? undefined : `${b.score_total} of 100`}>
          <div className="border-b px-5 py-3"><MatchReasons reasons={b.match_reasons} /></div>
          <ScoreLines id={b.id} />
        </Section>
        <People bid={b} onSaved={onSaved} />
      </div>
    </div>
  );
}

function People({ bid: b, onSaved }: { bid: BidDetail; onSaved: (bid: BidDetail) => void }) {
  const can = useCan()("work_bids");
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/people"), staleTime: 300_000 });
  const set = useMutation({
    mutationFn: ({ field, body }: { field: "owner" | "priority"; body: unknown }) => api<BidDetail>(`/bids/${b.id}/${field}`, { method: "PUT", body }),
    onSuccess: onSaved,
    onError: (e) => toast.error(errorText(e)),
  });
  const box = `${selectClass} block w-full text-foreground`;
  return (
    <Section title="Who and how urgent">
      <div className="space-y-4 p-5">
        <label className="block space-y-1 text-xs text-muted-foreground">
          Owner
          <select className={box} disabled={!can || set.isPending} value={b.owner?.id ?? ""} onChange={(e) => set.mutate({ field: "owner", body: { owner_id: e.target.value ? Number(e.target.value) : null } })}>
            <option value="">No owner</option>
            {b.owner && !people.data?.some((p) => p.id === b.owner!.id) && <option value={b.owner.id}>{b.owner.name}</option>}
            {people.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className="block space-y-1 text-xs text-muted-foreground">
          Priority
          <select className={box} disabled={!can || set.isPending} value={b.priority ?? ""} onChange={(e) => set.mutate({ field: "priority", body: { priority: e.target.value || null } })}>
            <option value="">No priority</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
        </label>
      </div>
    </Section>
  );
}
