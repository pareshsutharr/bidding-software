"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Deadline, Empty, ErrorState, Known, Loading, MockBadge, PageHeader, StatusBadge } from "@/components/common";
import { Pager } from "@/components/pager";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { formatDate, formatDateTime, formatMoney, formatNumber } from "@/lib/format";
import type { Stage, SubmissionPage, SubmissionRow } from "@/lib/types";

const SIZE = 50;
const STAGES: [Stage, string, string][] = [
  ["ready", "Ready to submit", "No bid is ready to submit. A bid comes here when its price is approved."],
  ["waiting", "Waiting for the result", "No submitted bid is waiting for a result."],
  ["finished", "Finished", "No result has been recorded yet."],
];

export default function SubmissionsPage() {
  const asked = useSearchParams().get("stage");
  const [stage, setStage] = useState<Stage>(STAGES.find(([key]) => key === asked)?.[0] ?? "waiting");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["submissions", stage, page], queryFn: () => api<SubmissionPage>(`/submissions?stage=${stage}&page=${page}&page_size=${SIZE}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Submitted and results" description="Bids ready for GeM, bids that wait for the buyer, and how the finished ones ended." />
      <Tabs value={stage} onValueChange={(value) => { setStage(value as Stage); setPage(1); }}>
        <div className="overflow-x-auto"><TabsList>{STAGES.map(([key, label]) => <TabsTrigger key={key} value={key}>{label} ({list.data?.counts[key] ?? "…"})</TabsTrigger>)}</TabsList></div>
      </Tabs>
      <div className="mt-3">
        {list.isPending ? <Loading /> : list.isError ? <ErrorState error={list.error} retry={list.refetch} /> : list.data.items.length === 0 ? <Empty>{STAGES.find(([key]) => key === stage)![2]}</Empty> : (
          <>
            <ul className="panel divide-y overflow-hidden">{list.data.items.map((b) => <Row key={b.bid_id} b={b} stage={stage} />)}</ul>
            <Pager page={page} size={SIZE} total={list.data.total} onPage={setPage} />
          </>
        )}
      </div>
    </>
  );
}

function Row({ b, stage }: { b: SubmissionRow; stage: Stage }) {
  return (
    <li>
      <Link href={`/bids/${b.bid_id}?tab=${stage === "ready" ? "submit" : "results"}`} className="grid gap-x-5 gap-y-1.5 px-5 py-4 outline-none transition-colors hover:bg-muted/50 focus-visible:bg-accent md:grid-cols-[minmax(0,1fr)_11.5rem_9rem_13rem] md:items-center">
        <span className="min-w-0">
          <span className="block truncate font-medium"><Known value={b.title} /></span>
          <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} {b.organisation}</span>
          {b.marked_at && <span className="block text-xs text-muted-foreground">Marked as submitted {formatDateTime(b.marked_at)}, before this app was used</span>}
          {b.submitted_at && <span className="block text-xs text-muted-foreground">Submitted {formatDateTime(b.submitted_at)}, reference {b.reference}</span>}
          {b.submitted_at && !b.has_acknowledgement && <b className="text-xs font-medium text-amber-800">Acknowledgement not added</b>}
        </span>
        <span><StatusBadge status={b.status} /></span>
        <span className="tabular-nums">{b.submitted_at ? formatMoney(b.total) : ""}{b.our_rank && <span className="block text-xs text-muted-foreground">L{b.our_rank}{b.gap_percent !== null && b.our_rank !== 1 && `, ${formatNumber(b.gap_percent)}% above L1`}</span>}</span>
        {stage === "ready" ? <Deadline at={b.closes_at} /> : stage === "waiting" ? (b.question_due ? <span><span className="text-xs">Answer the buyer:</span><Deadline at={b.question_due} past="Late" exact /></span> : <span className="text-muted-foreground">Nothing to answer</span>) : <span>{b.decided_on && formatDate(b.decided_on)}{b.reason && <span className="block text-xs text-muted-foreground">{b.reason}</span>}</span>}
      </Link>
    </li>
  );
}
