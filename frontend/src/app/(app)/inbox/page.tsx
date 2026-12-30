"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, PartyPopper } from "lucide-react";
import { useState } from "react";
import { AddBids } from "@/components/add-bids";
import { BidPdfs } from "@/components/bid-pdfs";
import { Empty, ErrorState, Loading, PageHeader } from "@/components/common";
import { useFetching } from "@/components/gem-bids";
import { NewBid } from "@/components/flow";
import { Pager } from "@/components/pager";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { BidPage } from "@/lib/types";

const SIZE = 25;

export default function NewBidsPage() {
  const [show, setShow] = useState("true");
  const [asked, setPage] = useState(1);
  const load = (page: number) => `view=inbox&sort=ours_first&page_size=${SIZE}&page=${page}${show === "all" ? "" : `&matched=${show}`}`;
  const query = load(asked);
  const bids = useQuery({ queryKey: ["bids", "inbox", query], queryFn: () => api<BidPage>(`/bids?${query}`), placeholderData: keepPreviousData });
  const fetching = useFetching();
  // The last bid of the last page was decided: go to the page before it.
  const last = Math.max(1, Math.ceil((bids.data?.total ?? asked * SIZE) / SIZE));
  if (asked > last && !bids.isPlaceholderData) setPage(last);

  return (
    <>
      <PageHeader title="New bids" description="Say yes or no to each one. Bids for our own products come first, then the best score."><AddBids /></PageHeader>
      <BidPdfs />
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <Tabs value={show} onValueChange={(v) => { setShow(String(v)); setPage(1); }}>
          <TabsList aria-label="Show">
            <TabsTrigger value="true">Fit our keywords</TabsTrigger>
            <TabsTrigger value="false">Others</TabsTrigger>
            <TabsTrigger value="all">All</TabsTrigger>
          </TabsList>
        </Tabs>
        <p className="text-muted-foreground" aria-live="polite">{bids.data && `${formatNumber(bids.data.total)} waiting`}</p>
      </div>
      {bids.isPending ? <Loading /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : bids.data.items.length === 0 ? (
        fetching ? <Empty icon={Download}>Bids are being fetched from GeM. They show up here by themselves.</Empty>
          : <Empty icon={PartyPopper} href="/keywords" action="Check your keywords">Nothing is waiting here.</Empty>
      ) : (
        <ul className="panel divide-y overflow-hidden">{bids.data.items.map((b) => <NewBid key={b.id} bid={b} />)}</ul>
      )}
      <Pager page={asked} total={bids.data?.total ?? 0} size={SIZE} onPage={setPage} />
    </>
  );
}
