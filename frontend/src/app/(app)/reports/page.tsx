"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, FileCheck2, Inbox, Send, ThumbsUp, Trophy, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { ErrorState, FactGrid, Loading, PageHeader, Section, selectClass, type Tone } from "@/components/common";
import { Stat } from "@/components/stat";
import { buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { Analytics, Report, WinRate } from "@/lib/types";
import { cn } from "@/lib/utils";

const STEPS: ["added" | "accepted" | "approved" | "submitted" | "won", string, LucideIcon, Tone][] = [
  ["added", "Added", Inbox, "indigo"],
  ["accepted", "Accepted", ThumbsUp, "sky"],
  ["approved", "Approved", FileCheck2, "amber"],
  ["submitted", "Submitted", Send, "green"],
  ["won", "Won", Trophy, "green"],
];

export default function ReportsPage() {
  const [period, setPeriod] = useState("90");
  const report = useQuery({ queryKey: ["reports", period], queryFn: () => api<Report>(`/reports?period=${period}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Reports" description="What came in, what you did with it, and what you won.">
        <select aria-label="Period" className={selectClass} value={period} onChange={(e) => setPeriod(e.target.value)}>
          <option value="30">Last 30 days</option><option value="90">Last 90 days</option><option value="365">Last 365 days</option><option value="all">All time</option>
        </select>
        <a href={`/api/reports/tenders.csv?period=${period}&view=mine`} download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><Download aria-hidden />My tenders (CSV)</a>
        <a href={`/api/reports/tenders.csv?period=${period}&view=all`} download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><Download aria-hidden />All tenders (CSV)</a>
      </PageHeader>
      {report.isPending ? <Loading /> : report.isError ? <ErrorState error={report.error} retry={report.refetch} /> : <Figures r={report.data} />}
      <Results period={period} />
    </>
  );
}

function Figures({ r }: { r: Report }) {
  return (
    <div className="space-y-5">
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-label="Steps taken">
        {STEPS.map(([key, label, icon, tone]) => <Stat key={key} label={label} value={r[key]} icon={icon} tone={tone} />)}
      </ul>
      <FactGrid className="grid-cols-2 lg:grid-cols-5" facts={[
        ...([["Turned down", r.turned_down], ["Lost", r.lost], ["Disqualified", r.disqualified], ["Missed", r.missed]] as const).map(([label, n]) => [label, <b key={label} className="font-semibold tabular-nums">{formatNumber(n)}</b>] as const),
        ["Order value of bids won", <span key="value"><b className="font-semibold">{r.won ? formatMoney(r.won_value) : "none won yet"}</b>{r.won_value_unknown > 0 && <span className="text-xs text-muted-foreground"> ({r.won_value_unknown} won without an order value)</span>}</span>],
      ]} />
      <p className="text-xs text-muted-foreground">Each number counts tenders that took that step in this period. Won, lost and disqualified are counted by the date of the result.</p>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Section title="Workload" description="Accepted tenders of each person">
          {r.people.length === 0 ? <p className="px-5 py-4 text-muted-foreground">No accepted tender has an owner yet.</p> : (
            <div className="overflow-x-auto"><table className="w-full text-left">
              <thead className="table-head"><tr><th className="px-5 py-3">Name</th><th className="px-3 py-3 text-right">To submit</th><th className="px-3 py-3 text-right">Closing in 7 days</th><th className="px-3 py-3 text-right">Waiting for result</th><th className="px-3 py-3 text-right">Submitted</th><th className="px-5 py-3 text-right">Won</th></tr></thead>
              <tbody className="divide-y">{r.people.map((p) => <tr key={p.name}><td className="px-5 py-3 font-medium">{p.name}</td>{[p.open, p.due_soon, p.waiting, p.submitted, p.won].map((n, i) => <td key={i} className="px-3 py-3 text-right tabular-nums last:pr-5">{n}</td>)}</tr>)}</tbody>
            </table></div>
          )}
        </Section>
        <Reasons title="Why tenders were turned down" rows={r.reasons} none="None were turned down." />
      </div>
    </div>
  );
}

/** The bar shows the size, the number beside it says it exactly. */
const Bar = ({ part, whole }: { part: number; whole: number }) => (
  <span aria-hidden className="block h-2 overflow-hidden rounded-r-full bg-muted/70"><span className="block h-full rounded-r-full bg-primary" style={{ width: part ? `max(2px, ${(part * 100) / whole}%)` : 0 }} /></span>
);

function Results({ period }: { period: string }) {
  const query = useQuery({ queryKey: ["reports", "results", period], queryFn: () => api<Analytics>(`/reports/results?period=${period}`), placeholderData: keepPreviousData });
  if (query.isPending) return <Loading />;
  if (query.isError) return <ErrorState error={query.error} retry={query.refetch} />;
  const a = query.data;
  const found = a.funnel[0][1];
  return (
    <div className="mt-5 space-y-5">
      <Section title="From found to won" description="Follows the tenders added in this period, so recent ones may still move on.">
        <div className="overflow-x-auto"><table className="w-full text-left">
          <thead className="table-head"><tr><th className="px-5 py-3">Step</th><th className="w-2/5 px-3 py-3 max-md:hidden"><span className="sr-only">Bar</span></th><th className="px-3 py-3 text-right">Tenders</th><th className="px-3 py-3 text-right">Of the step before</th><th className="px-5 py-3 text-right">Of all found</th></tr></thead>
          <tbody className="divide-y">{a.funnel.map(([step, n], i) => (
            <tr key={step}><td className="px-5 py-3 font-medium">{step}</td><td className="px-3 py-3 max-md:hidden"><Bar part={n} whole={found} /></td><td className="px-3 py-3 text-right font-medium tabular-nums">{formatNumber(n)}</td><td className="px-3 py-3 text-right tabular-nums">{i ? share(n, a.funnel[i - 1][1]) : ""}</td><td className="px-5 py-3 text-right tabular-nums">{i ? share(n, found) : ""}</td></tr>
          ))}</tbody>
        </table></div>
      </Section>
      <Section title="Results" description={`Finished means won, lost or disqualified. A win rate is shown only from ${a.needed} results on.`}>
        <div className="space-y-1 px-5 py-4">
          <p>Won <b>{a.overall.won}</b> of <b>{a.overall.finished}</b> finished bids{a.overall.percent !== null && <> (<b>{a.overall.percent}%</b>)</>}. Average gap to L1 where we were not L1: <b>{a.gap_percent === null ? "not known" : `${formatNumber(a.gap_percent)}%`}</b>{a.gap_bids > 0 && ` (from ${a.gap_bids} ${a.gap_bids === 1 ? "bid" : "bids"})`}.</p>
          {a.gap_unknown > 0 && <p className="text-xs text-muted-foreground">{a.gap_unknown} lost {a.gap_unknown === 1 ? "bid has" : "bids have"} no L1 price or rank, so {a.gap_unknown === 1 ? "it is" : "they are"} left out of the gap.</p>}
        </div>
      </Section>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Rates title="Win rate by category" rows={a.by_category} />
        <Rates title="Win rate by buyer" rows={a.by_buyer} />
        <Reasons title="Why bids were lost" rows={a.loss_reasons} />
        <Reasons title="Why bids were disqualified" rows={a.disqualified_reasons} />
      </div>
    </div>
  );
}

const share = (part: number, whole: number) => (!whole ? "–" : part && part * 100 < whole ? "under 1%" : `${Math.round((part * 100) / whole)}%`);

function Rates({ title, rows }: { title: string; rows: WinRate[] }) {
  return (
    <Section title={title}>
      {rows.length === 0 ? <p className="px-5 py-4 text-muted-foreground">No results yet.</p> : (
        <div className="overflow-x-auto"><table className="w-full text-left">
          <thead className="table-head"><tr><th className="px-5 py-3">Name</th><th className="px-3 py-3 text-right">Won</th><th className="px-3 py-3 text-right">Finished</th><th className="px-5 py-3 text-right">Win rate</th></tr></thead>
          <tbody className="divide-y">{rows.map((r, i) => <tr key={i}><td className="px-5 py-3 break-words">{r.name ?? "Not known"}</td><td className="px-3 py-3 text-right tabular-nums">{r.won}</td><td className="px-3 py-3 text-right tabular-nums">{r.finished}</td><td className="px-5 py-3 text-right tabular-nums">{r.percent === null ? <span className="text-muted-foreground">too few</span> : `${r.percent}%`}</td></tr>)}</tbody>
        </table></div>
      )}
    </Section>
  );
}

function Reasons({ title, rows, none = "None recorded." }: { title: string; rows: Analytics["loss_reasons"]; none?: string }) {
  const most = Math.max(...rows.map((x) => x.tenders), 0);
  return (
    <Section title={title}>
      {rows.length === 0 ? <p className="px-5 py-4 text-muted-foreground">{none}</p> : (
        <ul className="space-y-3.5 px-5 py-4">
          {rows.map((x) => (
            <li key={x.reason} className="space-y-1.5">
              <p className="flex justify-between gap-3"><span className="min-w-0 break-words">{x.reason}</span><b className="font-semibold tabular-nums">{formatNumber(x.tenders)}</b></p>
              <Bar part={x.tenders} whole={most} />
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
