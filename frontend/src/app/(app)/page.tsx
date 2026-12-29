"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Ban, Briefcase, CalendarPlus, CircleCheck, CircleHelp, ClipboardList, Clock3, FileCheck2, FileX2, Flame, Inbox, PackageCheck, Target } from "lucide-react";
import Link from "next/link";
import { TenderButtons } from "@/components/add-tender";
import { Deadline, Empty, ErrorState, Known, Loading, MockBadge, More, PageHeader, Section, StatusBadge } from "@/components/common";
import { OursBadge, ScoreBadge, ScoreRing } from "@/components/score";
import { useCan } from "@/components/shell";
import { Stat, type StatProps } from "@/components/stat";
import { Timeline } from "@/components/timeline";
import { api } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { BidGroup, BidRow, Dashboard, Deadlines, LogEvent, MissingSummary, Today } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function DashboardPage() {
  const can = useCan();
  const today = useQuery({ queryKey: ["today"], queryFn: () => api<Today>("/today"), refetchInterval: 60_000 });
  const dashboard = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/dashboard"), refetchInterval: 60_000 });
  if (today.isPending || dashboard.isPending) return <Loading />;
  if (today.isError) return <ErrorState error={today.error} retry={today.refetch} />;
  if (dashboard.isError) return <ErrorState error={dashboard.error} retry={dashboard.refetch} />;
  const { approvals, mine, uploads_waiting, unowned } = today.data;
  const d = dashboard.data;
  return (
    <>
      <PageHeader title="Dashboard" description="What came in, what needs a decision and how ready the documents are."><TenderButtons /></PageHeader>
      <div className="space-y-6">
        {(uploads_waiting > 0 || unowned > 0) && (
          <div className="flex gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-amber-950">
            <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0 text-amber-700" />
            <ul className="space-y-1">
              {uploads_waiting > 0 && <li><Link className="font-medium underline underline-offset-4" href="/uploads">{uploads_waiting} {uploads_waiting === 1 ? "upload needs" : "uploads need"} your attention</Link></li>}
              {unowned > 0 && <li>{unowned} active {unowned === 1 ? "bid has" : "bids have"} no owner.</li>}
            </ul>
          </div>
        )}
        <Tenders d={d} />
        <Papers />
        <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,2fr)_minmax(20rem,1fr)]">
          <div className="space-y-6">
            {approvals && approvals.total > 0 && <Group title="Waiting for approval" group={approvals} empty="" />}
            <Section title="Best open tenders" description="Only our products first, then the highest scores" action={<More href="/inbox">View all</More>}>
              {d.top.length === 0 ? <Empty inside>Nothing needs attention. Open tenders with a score of 50 or more show up here.</Empty> : <ul className="divide-y">{d.top.map((b) => <TopTender key={b.id} bid={b} />)}</ul>}
            </Section>
            {can("work_bids") && <Group title="My bids to work on" group={mine} empty="You have no bids in progress." href="/inbox" action="Open the Tender Inbox" />}
            {approvals?.total === 0 && <Group title="Waiting for approval" group={approvals} empty="Nothing is waiting for approval." />}
          </div>
          <div className="space-y-6">
            <Upcoming />
            <Recent />
          </div>
        </div>
      </div>
    </>
  );
}

function Tenders({ d }: { d: Dashboard }) {
  const tiles: StatProps[] = [
    { label: "Total tenders", value: d.total, icon: Inbox, href: "/bids?closing=all" },
    { label: "Added today", value: d.added_today, icon: CalendarPlus, tone: "sky", href: "/bids?closing=all&sort=created_at&descending=true" },
    { label: "Relevant", value: d.relevant, icon: Target, tone: "indigo", note: "Score 50+", href: "/scoring" },
    { label: "High score", value: d.high, icon: Flame, tone: "red", note: "Score 80+", href: "/scoring" },
    { label: "Waiting for a decision", value: d.waiting, icon: Clock3, tone: "amber", href: "/inbox" },
    { label: "My tenders", value: d.mine, icon: Briefcase, tone: "green", href: "/my-tenders" },
    { label: "Rejected and auctions", value: d.rejected, icon: Ban, href: "/rejected" },
  ];
  return (
    <section aria-label="Tenders" className="space-y-2.5">
      <h2 className="eyebrow">Tenders</h2>
      <ul aria-label="Summary" className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-7">{tiles.map((t) => <Stat key={t.label} {...t} />)}</ul>
      <Stages stages={d.stages} />
    </section>
  );
}

/** How many tenders stand at each step now. The bar is the share of the largest step. */
function Stages({ stages }: { stages: Dashboard["stages"] }) {
  const most = Math.max(1, ...stages.map(([, n]) => n));
  return (
    <section aria-label="Progress" className="panel p-4">
      <h3 className="text-xs text-muted-foreground">Tenders at each stage now</h3>
      <ol className="mt-3 grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-5">
        {stages.map(([name, n]) => (
          <li key={name}>
            <span className="flex items-baseline justify-between gap-2"><span>{name}</span><b className="font-semibold tabular-nums">{formatNumber(n)}</b></span>
            <span aria-hidden className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-primary" style={{ width: n ? `max(${(n / most) * 100}%, 0.375rem)` : 0 }} /></span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Papers() {
  const query = useQuery({ queryKey: ["missing-summary"], queryFn: () => api<MissingSummary>("/requirements/missing-summary"), refetchInterval: 120_000 });
  if (query.isPending) return <Loading rows={2} />;
  if (query.isError) return <ErrorState error={query.error} retry={query.refetch} />;
  const p = query.data;
  const tiles: StatProps[] = [
    { label: "Documents required", value: p.required, icon: ClipboardList, href: "/requirements" },
    { label: "Documents available", value: p.available, icon: FileCheck2, tone: "green", href: "/requirements" },
    { label: "Documents missing", value: p.missing, icon: FileX2, tone: "red", href: "/missing-documents" },
    { label: "Awaiting confirmation", value: p.awaiting, icon: CircleHelp, tone: "amber", href: "/missing-documents" },
    { label: "Packages made", value: p.packages, icon: PackageCheck, tone: "indigo", href: "/packages" },
  ];
  return (
    <section aria-label="Documents" className="space-y-2.5">
      <h2 className="eyebrow">Documents <span className="tracking-normal normal-case">· compulsory ones, in the tenders you are preparing</span></h2>
      <ul aria-label="Documents summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">{tiles.map((t) => <Stat key={t.label} {...t} />)}</ul>
    </section>
  );
}

const row = "gap-x-4 gap-y-1.5 px-5 py-3.5 outline-none transition-colors hover:bg-muted/60 focus-visible:bg-accent";

function TopTender({ bid: b }: { bid: BidRow }) {
  return (
    <li>
      <Link href={`/bids/${b.id}`} className={cn(row, "flex flex-wrap items-center")}>
        <ScoreRing total={b.score_total} level={b.score_level} />
        <span className="min-w-0 flex-1 basis-60">
          <span className="block truncate font-medium">{b.title ?? "Item not known"}</span>
          <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} · {b.organisation ?? b.ministry ?? "Buyer not known"} <OursBadge show={b.only_our_products} /></span>
        </span>
        <Deadline at={b.closes_at} className="sm:text-right" />
      </Link>
    </li>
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
              <Link href={`/bids/${d.bid_id}${d.kind === "clarification" ? "?tab=results" : ""}`} className={cn(row, "block space-y-1")}>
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

function Recent() {
  const query = useQuery({ queryKey: ["activity", "recent"], queryFn: () => api<LogEvent[]>("/activity?limit=15"), refetchInterval: 60_000 });
  if (query.isPending) return <Loading rows={4} />;
  if (query.isError) return <ErrorState error={query.error} retry={query.refetch} />;
  return (
    <Section title="Recent activity" description="Latest actions across all tenders" action={<More href="/activity">Full log</More>}>
      {query.data.length === 0 ? <Empty inside>Nothing has happened yet.</Empty> : (
        <div tabIndex={0} role="group" aria-label="Latest actions" className="max-h-[28rem] overflow-y-auto px-5 py-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset"><Timeline events={query.data} /></div>
      )}
    </Section>
  );
}

function Group({ title, group, ...empty }: { title: string; group: BidGroup; empty: string; href?: string; action?: string }) {
  return (
    <Section title={title} count={group.total} description={group.total > group.items.length ? `Showing the ${group.items.length} closest deadlines` : undefined}>
      {group.items.length === 0 ? <Empty inside href={empty.href} action={empty.action}>{empty.empty}</Empty> : (
        <ul className="max-h-[32rem] divide-y overflow-y-auto">
          {group.items.map((bid) => (
            <li key={bid.id}>
              <Link href={`/bids/${bid.id}`} className={cn(row, "grid sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center")}>
                <span className="min-w-0 space-y-1.5">
                  <span className="block truncate font-medium"><Known value={bid.title} /></span>
                  <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    {bid.bid_number} {bid.is_mock && <MockBadge />} {bid.organisation}
                    {bid.changed_since_approval && <b className="text-red-700">Terms changed</b>}
                  </span>
                  <span className="flex flex-wrap items-center gap-1.5"><StatusBadge status={bid.status} /><ScoreBadge total={bid.score_total} level={bid.score_level} /><span className="ml-1 text-xs tabular-nums"><span className="text-muted-foreground">Value: </span><Known value={formatMoney(bid.estimated_value)} /></span></span>
                </span>
                <Deadline at={bid.closes_at} className="sm:text-right" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
