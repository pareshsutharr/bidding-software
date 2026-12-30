"use client";

import { CircleCheck } from "lucide-react";
import Link from "next/link";
import { Empty, ErrorState, Loading, PageHeader, Section } from "@/components/common";
import { WAITING, WorkRow } from "@/components/flow";
import { useCan } from "@/components/me";
import { useWork } from "@/components/nav";
import type { WorkItem } from "@/lib/types";

const Rows = ({ items }: { items: WorkItem[] }) => <ul className="divide-y">{items.map((i) => <WorkRow key={i.bid.id} item={i} />)}</ul>;

export default function MyBidsPage() {
  const works = useCan()("work_bids");
  const work = useWork();
  const items = work.data?.items ?? [];
  const mine = items.filter((i) => i.next && !i.next.waiting);
  const others = (["manager", "buyer", "app"] as const).map((who) => [who, items.filter((i) => i.next?.waiting === who)] as const).filter(([, list]) => list.length);
  const rest = items.filter((i) => !i.next);
  return (
    <>
      <PageHeader title="My bids" description="Every bid you said yes to, with the one thing to do now. The closest deadline is first." />
      {work.isPending ? <Loading /> : work.isError ? <ErrorState error={work.error} retry={work.refetch} /> : items.length === 0 ? (
        <Empty href="/inbox" action="Look at the new bids">You are not working on a bid yet. Accept one, and it shows up here.</Empty>
      ) : (
        <div className="space-y-6">
          {works && (
            <Section title="Needs you" count={mine.length}>
              {mine.length ? <Rows items={mine} /> : <Empty inside icon={CircleCheck}>Nothing needs you now.</Empty>}
            </Section>
          )}
          {others.map(([who, list]) => <Section key={who} title={WAITING[who]} count={list.length}><Rows items={list} /></Section>)}
          {rest.length > 0 && <Section title={works ? "Closed" : "Bids in progress"} count={rest.length}><Rows items={rest} /></Section>}
          {work.data.total > items.length && <p className="text-muted-foreground">Showing the {items.length} closest deadlines of {work.data.total}.</p>}
        </div>
      )}
      <p className="mt-6 text-muted-foreground"><Link href="/bids?closing=all&status=MISSED" className="font-medium text-primary hover:underline">Bids that closed before we submitted</Link></p>
    </>
  );
}
