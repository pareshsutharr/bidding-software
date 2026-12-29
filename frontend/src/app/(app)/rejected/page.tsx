"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Undo2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, MockBadge, PageHeader } from "@/components/common";
import { Pager } from "@/components/pager";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";
import { formatBidDate, formatStatus } from "@/lib/format";
import type { BidDetail, BidPage } from "@/lib/types";

const SIZE = 50;
const AUCTION = "Reverse auction. It has no bid document of its own, so it is kept out of the inbox.";

export default function RejectedPage() {
  const client = useQueryClient();
  const can = useCan();
  const [page, setPage] = useState(1);
  const bids = useQuery({ queryKey: ["bids", "rejected", page], queryFn: () => api<BidPage>(`/bids?view=rejected&closing=all&sort=closes_at&descending=true&page_size=${SIZE}&page=${page}`), placeholderData: keepPreviousData });
  const restore = useMutation({
    mutationFn: (id: number) => api<BidDetail>(`/bids/${id}/transition`, { method: "POST", body: { action: "restore", from_status: "FILTERED_OUT" } }),
    onSuccess: (b) => { toast.success(`${b.bid_number} is back in the inbox.`); client.invalidateQueries(); },
    onError: (e) => toast.error(errorText(e)),
  });
  return (
    <>
      <PageHeader title="Rejected & Auctions" description="Tenders your team rejected, and reverse auctions. The latest closing date comes first." />
      {bids.isPending ? <Loading /> : bids.isError ? <ErrorState error={bids.error} retry={bids.refetch} /> : bids.data.total === 0 ? <Empty>Nothing has been rejected.</Empty> : (
        <div className="panel overflow-x-auto">
          <table className="w-full min-w-[850px] text-left">
            <thead className="table-head"><tr>{["Tender", "Type", "Closing", "Reason", ""].map((h, i) => <th key={i} className="px-4 py-3 font-medium">{h}</th>)}</tr></thead>
            <tbody className="divide-y">
              {bids.data.items.map((b) => {
                const auction = b.status === "NEW";
                return (
                  <tr key={b.id} className="align-top transition-colors hover:bg-muted/40">
                    <td className="max-w-md px-4 py-3"><Link href={`/bids/${b.id}`} className="line-clamp-2 font-medium hover:text-primary hover:underline">{b.title ?? "Item not known"}</Link><span className="flex gap-1.5 text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />}</span></td>
                    <td className="px-4 py-3 whitespace-nowrap"><Chip tone={auction ? "amber" : "slate"}>{auction ? "Reverse auction" : b.status === "FILTERED_OUT" ? "Rejected by us" : formatStatus(b.status)}</Chip></td>
                    <td className="px-4 py-3 whitespace-nowrap">{formatBidDate(b.closes_at)}</td>
                    <td className="max-w-sm px-4 py-3 text-muted-foreground">{auction ? AUCTION : (b.decision_reason ?? "No reason recorded")}</td>
                    <td className="px-4 py-3 text-right">{b.status === "FILTERED_OUT" && can("work_bids") && <Button size="sm" variant="outline" disabled={restore.isPending} onClick={() => restore.mutate(b.id)}><Undo2 /> Back to inbox</Button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <Pager page={page} total={bids.data?.total ?? 0} size={SIZE} onPage={setPage} />
    </>
  );
}
