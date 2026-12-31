"use client";

import { useQuery } from "@tanstack/react-query";
import { BriefcaseBusiness, ChevronRight, CircleCheck, Send, Sparkles, Trophy } from "lucide-react";
import Link from "next/link";
import { AddBids } from "@/components/add-bids";
import { BidPdfs } from "@/components/bid-pdfs";
import { Deadline, Empty, ErrorState, Loading, MockBadge, More, PageHeader, Section } from "@/components/common";
import { NewBid, WorkRow } from "@/components/flow";
import { useCan, useMe } from "@/components/me";
import { useHome, useWork } from "@/components/nav";
import { Stat } from "@/components/stat";
import { WaitingDocuments } from "@/components/waiting";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { Deadlines, Task } from "@/lib/types";

const SHOWN = 6;

export default function HomePage() {
  const me = useMe();
  const home = useHome();
  if (home.isPending) return <Loading />;
  if (home.isError) return <ErrorState error={home.error} retry={home.refetch} />;
  const h = home.data;
  return (
    <>
      <PageHeader title={`Hello, ${me.data?.name.split(" ")[0]}`} description="Here is what needs you now."><AddBids /></PageHeader>
      <WaitingDocuments />
      <BidPdfs />
      <div className="space-y-6">
        <ul aria-label="Summary" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="New bids for us" value={h.new} icon={Sparkles} tone="indigo" note={h.added_today ? `${formatNumber(h.added_today)} came in today` : "None came in today"} href="/inbox" />
          <Stat label="In progress" value={h.in_work} icon={BriefcaseBusiness} tone="sky" note="Being prepared" href="/my-tenders" />
          <Stat label="Submitted" value={h.with_buyer} icon={Send} tone="amber" note="Waiting for the buyer" href="/submissions" />
          <Stat label="Won" value={h.won} icon={Trophy} tone="green" note="So far" href="/submissions?stage=finished" />
        </ul>
        <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="space-y-6">
            <DoNext />
            <Section title="Best new bids" description="Bids for our own products first, then the best score" action={<More href="/inbox">See all</More>}>
              {h.best.length === 0 ? <Empty inside>No new bid with a good score is waiting.</Empty> : <ul className="divide-y">{h.best.map((b) => <NewBid key={b.id} bid={b} short />)}</ul>}
            </Section>
          </div>
          <div className="space-y-6">
            <Upcoming />
            {h.tasks.length > 0 && <Tasks tasks={h.tasks} />}
          </div>
        </div>
      </div>
    </>
  );
}

/** One line and one button for every bid that waits for this person. */
function DoNext() {
  const works = useCan()("work_bids");
  const work = useWork();
  if (work.isPending) return <Loading rows={3} />;
  if (work.isError) return <ErrorState error={work.error} retry={work.refetch} />;
  const mine = work.data.items.filter((i) => i.next && !i.next.waiting);
  if (!works && mine.length === 0) return null;
  return (
    <Section title="Do this next" count={mine.length} description={mine.length ? "The closest deadline first" : undefined} action={mine.length > SHOWN && <More href="/my-tenders">See all {formatNumber(mine.length)}</More>}>
      {mine.length === 0
        ? <Empty inside icon={CircleCheck} href="/inbox" action="Look at the new bids">{work.data.total ? "Nothing needs you now. Your bids wait for someone else." : "You are not working on a bid yet. Accept one, and the app tells you what to do."}</Empty>
        : <ul className="divide-y">{mine.slice(0, SHOWN).map((i) => <WorkRow key={i.bid.id} item={i} />)}</ul>}
    </Section>
  );
}

const row = "px-5 py-3.5 outline-none transition-colors hover:bg-muted/60 focus-visible:bg-accent";

/** Things that belong to no single bid. */
function Tasks({ tasks }: { tasks: Task[] }) {
  return (
    <Section title="When you have a minute" label="Tasks">
      <ul className="divide-y">
        {tasks.map((t) => (
          <li key={t.link + t.title}>
            <Link href={t.link} className={`${row} flex items-center gap-3`}>
              <span className="min-w-0 flex-1"><span className="block font-medium">{t.title}</span><span className="block text-xs text-muted-foreground">{t.detail}</span></span>
              <ChevronRight aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            </Link>
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** What must be done on GeM in the next seven days. A late answer stays here until it is marked. */
function Upcoming() {
  const query = useQuery({ queryKey: ["deadlines"], queryFn: () => api<Deadlines>("/deadlines"), refetchInterval: 60_000 });
  if (query.isPending) return <Loading rows={2} />;
  if (query.isError) return <ErrorState error={query.error} retry={query.refetch} />;
  const { items, total } = query.data;
  return (
    <Section title="Deadlines in the next 7 days" label="Upcoming deadlines" count={total} description={total > items.length ? `Showing the ${items.length} soonest` : undefined}>
      {items.length === 0 ? <p className="flex items-center gap-2 px-5 py-4 text-muted-foreground"><CircleCheck aria-hidden className="size-4 text-green-700" />Nothing is due.</p> : (
        <ul className="max-h-96 divide-y overflow-y-auto">
          {items.map((d, i) => (
            <li key={i}>
              <Link href={`/bids/${d.bid_id}${d.kind === "clarification" ? "?tab=results" : ""}`} className={`${row} block space-y-1`}>
                <span className="block text-xs font-medium text-muted-foreground">{d.kind === "clarification" ? "Answer the buyer" : "Submit the bid"}</span>
                <span className="block truncate font-medium">{d.title ?? "Item not known"}</span>
                <span className="block text-xs text-muted-foreground">{d.bid_number} {d.is_mock && <MockBadge />} · {d.owner ?? "No owner"}</span>
                <Deadline at={d.due_at} past="Late" exact={d.kind === "clarification"} />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
