"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Empty, ErrorState, Loading, PageHeader } from "@/components/common";
import { Pager } from "@/components/pager";
import { ScoreBadge, ScoreRing } from "@/components/score";
import { buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { BidPage } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ScoreTable } from "./score-table";

const SIZE = 50;

export default function ScoringPage() {
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const bids = useQuery({ queryKey: ["bids", "scoring", page], queryFn: () => api<BidPage>(`/bids?closing=all&sort=score&descending=true&page_size=${SIZE}&page=${page}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Tender Scoring" description="Why each tender got its score. Open a row to see every rule.">
        <Link href="/keywords" className={buttonVariants({ size: "sm", variant: "outline" })}><SlidersHorizontal /> Change the rules</Link>
      </PageHeader>
      {bids.isPending ? <Loading /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : bids.data.total === 0 ? <Empty>There are no tenders yet.</Empty> : (
        <ul className="space-y-2.5">
          {bids.data.items.map((b) => (
            <li key={b.id} className="panel overflow-hidden">
              <button aria-expanded={open === b.id} onClick={() => setOpen(open === b.id ? null : b.id)} className="flex w-full items-center gap-4 px-4 py-3 text-left outline-none transition-colors hover:bg-muted/50 focus-visible:bg-accent">
                <ScoreRing total={b.score_total} level={b.score_level} />
                <span className="min-w-0 flex-1"><span className="block truncate font-medium">{b.title ?? "Item not known"}</span><span className="text-xs text-muted-foreground">{b.bid_number} · {b.organisation ?? b.ministry ?? "Buyer not known"}</span></span>
                <span className="max-sm:hidden"><ScoreBadge total={b.score_total} level={b.score_level} /></span>
                <ChevronDown aria-hidden className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open === b.id && "rotate-180")} />
              </button>
              {open === b.id && <div className="space-y-3 border-t bg-muted/30 p-4"><ScoreTable id={b.id} /><Link href={`/bids/${b.id}`} className={buttonVariants({ size: "sm", variant: "outline" })}>Open this tender</Link></div>}
            </li>
          ))}
        </ul>
      )}
      <Pager page={page} total={bids.data?.total ?? 0} size={SIZE} onPage={(p) => { setPage(p); setOpen(null); }} />
    </>
  );
}
