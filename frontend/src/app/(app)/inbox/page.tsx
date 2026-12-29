"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, PartyPopper, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { TenderButtons } from "@/components/add-tender";
import { Deadline, Empty, ErrorState, Known, Loading, MockBadge, PageHeader } from "@/components/common";
import { Pager } from "@/components/pager";
import { ReasonDialog } from "@/components/reason-dialog";
import { MatchReasons, OursBadge, ScoreRing } from "@/components/score";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, errorText } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { BidDetail, BidPage, BidRow } from "@/lib/types";

const SIZE = 25;

export default function InboxPage() {
  const client = useQueryClient();
  const can = useCan();
  const [show, setShow] = useState("true");
  const [page, setPage] = useState(1);
  const [rejecting, setRejecting] = useState<BidRow | null>(null);
  const query = `view=inbox&sort=ours_first&page_size=${SIZE}&page=${page}${show === "all" ? "" : `&matched=${show}`}`;
  const bids = useQuery({ queryKey: ["bids", "inbox", query], queryFn: () => api<BidPage>(`/bids?${query}`), placeholderData: keepPreviousData });
  const decide = useMutation({
    mutationFn: ({ bid, action, reason }: { bid: BidRow; action: "shortlist" | "exclude"; reason?: string }) =>
      api<BidDetail>(`/bids/${bid.id}/transition`, { method: "POST", body: { action, reason, from_status: bid.status } }),
    onSuccess: (_, { bid, action }) => {
      toast.success(`${bid.bid_number} moved to ${action === "shortlist" ? "My Tenders" : "Rejected"}.`);
      setRejecting(null);
      if (bids.data?.items.length === 1 && page > 1) setPage(page - 1);
      client.invalidateQueries();
    },
    onError: (e) => { if (!rejecting) toast.error(errorText(e)); },
  });

  return (
    <>
      <PageHeader title="Tender Inbox" description="Open tenders waiting for your decision. Those with only our products come first, then the best score. Accept moves one to My Tenders. Reject moves it to Rejected & Auctions."><TenderButtons /></PageHeader>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
      <Tabs value={show} onValueChange={(v) => { setShow(String(v)); setPage(1); }}>
        <TabsList aria-label="Show">
          <TabsTrigger value="true">Keyword matches</TabsTrigger>
          <TabsTrigger value="false">No match</TabsTrigger>
          <TabsTrigger value="all">All</TabsTrigger>
        </TabsList>
      </Tabs>
      <p className="text-muted-foreground" aria-live="polite">{bids.data && `${formatNumber(bids.data.total)} waiting`}</p>
      </div>
      {bids.isPending ? <Loading /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : bids.data.items.length === 0 ? (
        <Empty icon={PartyPopper} href="/keywords" action="Check your keywords">Nothing is waiting here.</Empty>
      ) : (
        <ul className="panel divide-y overflow-hidden">
          {bids.data.items.map((b) => (
            <li key={b.id} className="grid gap-x-5 gap-y-3 px-5 py-4 transition-colors hover:bg-muted/40 lg:grid-cols-[minmax(0,1fr)_9rem_11.5rem_auto] lg:items-center">
              <div className="flex min-w-0 gap-4">
              <ScoreRing total={b.score_total} level={b.score_level} />
              <div className="min-w-0 space-y-1">
                <Link href={`/bids/${b.id}`} className="line-clamp-2 font-medium hover:text-primary hover:underline">{b.title ?? "Item not known"}</Link>
                <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} {b.organisation ?? b.ministry ?? "Buyer not known"}</p>
                <div className="flex flex-wrap items-center gap-1"><OursBadge show={b.only_our_products} /><MatchReasons reasons={b.match_reasons} /></div>
              </div>
              </div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs"><dt className="text-muted-foreground">Quantity</dt><dd><Known value={formatNumber(b.quantity)} /></dd><dt className="text-muted-foreground">Value</dt><dd><Known value={formatMoney(b.estimated_value)} /></dd></dl>
              <Deadline at={b.closes_at} />
              {can("work_bids") && (
                <div className="flex gap-2">
                  <Button size="sm" disabled={decide.isPending} aria-label={`Accept ${b.bid_number}`} onClick={() => decide.mutate({ bid: b, action: "shortlist" })}><Check /> Accept</Button>
                  <Button size="sm" variant="outline" disabled={decide.isPending} aria-label={`Reject ${b.bid_number}`} onClick={() => { decide.reset(); setRejecting(b); }}><X /> Reject</Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <Pager page={page} total={bids.data?.total ?? 0} size={SIZE} onPage={setPage} />
      {rejecting && <ReasonDialog title={`Reject ${rejecting.bid_number}`} description="You can bring it back to the inbox later." required pending={decide.isPending} error={decide.error} onConfirm={(reason) => decide.mutate({ bid: rejecting, action: "exclude", reason })} onClose={() => setRejecting(null)} />}
    </>
  );
}
