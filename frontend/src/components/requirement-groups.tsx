"use client";

import Link from "next/link";
import { Deadline, MockBadge } from "@/components/common";
import { RequirementItem } from "@/components/requirements";
import type { BidRequirements } from "@/lib/types";

/** Requirements of several tenders, one box for each tender. */
export function RequirementGroups({ bids }: { bids: BidRequirements[] }) {
  return (
    <div className="space-y-4">
      {bids.map((b) => (
        <section key={b.bid_id} aria-label={b.bid_number} className="panel overflow-hidden">
          <header className="flex flex-wrap items-start justify-between gap-3 border-b bg-muted/40 px-5 py-3.5">
            <div className="min-w-0 flex-1 basis-60">
              <Link href={`/bids/${b.bid_id}?tab=requirements`} className="font-medium text-primary hover:underline">{b.title ?? "Item not known"}</Link>
              <p className="text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} · {b.organisation ?? "Buyer not known"} · {b.done} of {b.total} settled</p>
            </div>
            <Deadline at={b.closes_at} />
          </header>
          <ul className="divide-y">{b.items.map((r) => <RequirementItem key={r.id} item={r} bidId={b.bid_id} />)}</ul>
        </section>
      ))}
    </div>
  );
}
