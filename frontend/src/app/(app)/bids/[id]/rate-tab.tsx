"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, Known, Loading, Section } from "@/components/common";
import { moneyInput } from "@/components/field";
import { ReasonDialog } from "@/components/reason-dialog";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { formatDate, formatDateTime, formatMoney, formatNumber, totalOf } from "@/lib/format";
import type { BidCosts, BidRates, PriceHistory, RateVersion } from "@/lib/types";
import { Costs, useCosts } from "./costs";

export function RateTab({ id, status }: { id: string; status: string }) {
  const can = useCan();
  const rates = useQuery({ queryKey: ["bid-rates", id], queryFn: () => api<BidRates>(`/bids/${id}/rates`) });
  if (rates.isPending) return <Loading />;
  if (rates.isError) return <ErrorState error={rates.error} retry={rates.refetch} />;
  const d = rates.data;
  const latest = d.versions[0];
  const differing = d.lines.filter((l) => l.differences.length);
  return (
    <div className="space-y-5">
      {differing.length > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">
          <p className="font-medium">Our product differs from what the buyer asks:</p>
          <ul className="list-disc pl-5">{differing.map((l) => <li key={l.id}>{l.title}: {l.differences.join(", ")}</li>)}</ul>
        </div>
      )}
      {d.outdated && <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">The items changed after these rates were proposed. Propose the rates again.</p>}
      {d.above_estimate && <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">The latest total is above the buyer&apos;s estimated value.</p>}
      {latest && <Decision key={latest.id} id={id} version={latest} rates={d} status={status} />}
      {d.blocked && !d.approved && <p className="text-muted-foreground">{d.blocked}</p>}
      {!d.blocked && can("work_bids") && <Propose key={`${latest?.id}-${d.lines.map((l) => l.id).join()}`} id={id} rates={d} />}
      {can("view_costs") && d.lines.length > 0 && <Costs id={id} locked={d.approved} />}
      {d.versions.length > 1 && (
        <Section title="Earlier rates"><div className="divide-y">
          {d.versions.slice(1).map((v) => <details key={v.id}><summary className="cursor-pointer px-5 py-3.5 hover:bg-muted/40"><VersionTitle version={v} approved={false} /></summary><VersionLines version={v} /></details>)}
        </div></Section>
      )}
    </div>
  );
}

function VersionTitle({ version: v, approved }: { version: RateVersion; approved: boolean }) {
  const [text, tone] = approved ? (["Approved", "green"] as const) : v.decision === "rejected" ? (["Rejected", "red"] as const) : v.decision === "approved" ? (["Approved before", "slate"] as const) : (["Not approved", "amber"] as const);
  return <><b>Version {v.version_no}: {formatMoney(v.total)}</b> <Chip dot tone={tone} className="mx-1">{text}</Chip> <span className="text-xs text-muted-foreground">{v.created_by}, {formatDateTime(v.created_at)}</span></>;
}

function VersionLines({ version: v }: { version: RateVersion }) {
  return (
    <div className="border-t">
      <ul className="divide-y">
        {v.lines.map((l, n) => (
          <li key={l.line_id} className="flex flex-wrap items-baseline justify-between gap-x-4 px-5 py-3.5">
            <span className="min-w-0 flex-1 basis-56 break-words">{n + 1}. {l.title}{l.product && <span className="block text-xs text-muted-foreground">{l.product}</span>}</span>
            <span className="tabular-nums">{formatNumber(l.quantity)} {l.unit} × {formatMoney(l.rate)} = <b>{formatMoney(l.amount)}</b></span>
          </li>
        ))}
      </ul>
      {(v.note || v.decision_note) && <div className="border-t px-5 py-3.5">{v.note && <p>Note: {v.note}</p>}{v.decision_note && <p className="text-rose-900">{v.decided_by}: {v.decision_note}</p>}</div>}
    </div>
  );
}

function Decision({ id, version, rates, status }: { id: string; version: RateVersion; rates: BidRates; status: string }) {
  const can = useCan();
  const client = useQueryClient();
  const [asking, setAsking] = useState<"approve" | "reject" | null>(null);
  const costs = useCosts(id, can("view_costs"));
  const decide = useMutation({
    mutationFn: ({ what, body }: { what: string; body: unknown }) => api<BidRates>(`/bids/${id}/rates/${version.id}/${what}`, { method: "POST", body }),
    onSuccess: (_, { what }) => { client.invalidateQueries(); setAsking(null); toast.success(what === "approve" ? "Rate approved. The bid is ready to submit." : "Rates rejected. The team has been told."); },
  });
  const deciding = can("decide_bids") && can("view_costs") && status === "RATE_PENDING" && !rates.approved;
  const outside = costs.data?.outside_limits ?? [];
  return (
    <section aria-label="Latest rates" className="panel overflow-hidden">
      <p className="px-5 py-4"><VersionTitle version={version} approved={rates.approved} /></p>
      <VersionLines version={version} />
      {rates.approved && <p className="border-t bg-green-50 px-5 py-3.5 text-green-800">Approved by {version.decided_by}, {formatDateTime(version.decided_at)}. Enter these rates on GeM yourself.</p>}
      {deciding && (
        <div className="space-y-3 border-t px-5 py-4">
          <Margin costs={costs.data} />
          {outside.map((o) => <p key={o} className="font-medium text-red-700">{o}. You must give a reason to approve it.</p>)}
          <div className="flex flex-wrap gap-2">
            <Button disabled={decide.isPending || rates.outdated || !costs.data} onClick={() => { decide.reset(); if (outside.length) setAsking("approve"); else decide.mutate({ what: "approve", body: {} }); }}>Approve {formatMoney(version.total)}</Button>
            <Button variant="outline" disabled={decide.isPending} onClick={() => { decide.reset(); setAsking("reject"); }}>Ask for new rates</Button>
          </div>
          {decide.isError && !asking && <ErrorState error={decide.error} />}
        </div>
      )}
      {asking && (
        <ReasonDialog
          title={asking === "approve" ? "Approve outside the limits" : "Ask for new rates"}
          description={asking === "approve" ? `${outside.join(". ")}. Only managers can see this reason.` : "Everyone on the team can read this. Do not write costs, margins or your limits here."}
          required
          pending={decide.isPending}
          error={decide.error}
          onConfirm={(reason) => decide.mutate(asking === "approve" ? { what: "approve", body: { override_reason: reason } } : { what: "reject", body: { reason } })}
          onClose={() => setAsking(null)}
        />
      )}
    </section>
  );
}

function Margin({ costs }: { costs: BidCosts | undefined }) {
  if (!costs) return null;
  const at = costs.at_latest;
  return at ? <p>Margin at this rate: <b className={at.margin.startsWith("-") ? "text-red-700" : ""}>{formatMoney(at.margin)} ({formatNumber(at.margin_percent)}%)</b></p> : <p className="text-amber-800">The margin is not known yet. Enter the costs below.</p>;
}

function Propose({ id, rates: d }: { id: string; rates: BidRates }) {
  const client = useQueryClient();
  const latest = d.versions[0];
  const [values, setValues] = useState<Record<number, string>>(() => Object.fromEntries(d.lines.map((l) => [l.id, latest?.lines.find((x) => x.line_id === l.id)?.rate ?? ""])));
  const total = totalOf(d.lines.map((l) => ({ quantity: l.quantity, rate: (values[l.id] ?? "").replaceAll(",", "") })));
  const save = useMutation({
    mutationFn: (note: string) => api<BidRates>(`/bids/${id}/rates`, { method: "POST", body: { note, rates: d.lines.map((l) => ({ line_id: l.id, rate: values[l.id].replaceAll(",", "").trim() })) } }),
    onSuccess: (data) => { client.invalidateQueries(); toast.success(`Rates version ${data.versions[0].version_no} saved.`); },
  });
  return (
    <Section title={latest ? "Propose new rates" : "Propose rates"} label="Propose rates" description="Rate for one unit, with GST and everything the buyer expects, such as delivery.">
      <form className="space-y-4 p-5" onSubmit={(e) => { e.preventDefault(); save.mutate(String(new FormData(e.currentTarget).get("note"))); }}>
        <ul className="space-y-4">
          {d.lines.map((l, n) => (
            <li key={l.id} className="space-y-1">
              <div className="flex flex-wrap items-end gap-x-4 gap-y-1">
                <div className="min-w-0 flex-1 basis-56"><Label htmlFor={`rate-${l.id}`} className="leading-snug break-words">{n + 1}. {l.title}</Label><p className="text-xs text-muted-foreground"><Known value={formatNumber(l.quantity)} /> {l.unit}{l.product && ` · ${l.product}`}</p></div>
                <Input id={`rate-${l.id}`} className="w-40 text-right tabular-nums" required {...moneyInput} placeholder="Rate in ₹" value={values[l.id] ?? ""} onChange={(e) => setValues({ ...values, [l.id]: e.target.value })} />
              </div>
              <History line={l.id} />
            </li>
          ))}
        </ul>
        <div className="space-y-1"><Label htmlFor="rate-note">Note for the manager (optional)</Label><Textarea id="rate-note" name="note" rows={2} maxLength={2000} /></div>
        {save.isError && <ErrorState error={save.error} />}
        <div className="flex flex-wrap items-center gap-4"><Button type="submit" disabled={save.isPending}>Save rates</Button><p>Total: <b className="tabular-nums">{total ? formatMoney(total) : "enter every rate"}</b></p></div>
      </form>
    </Section>
  );
}

/** What similar items went for. A range is given only when there are enough results. */
function History({ line }: { line: number }) {
  const past = useQuery({ queryKey: ["line-history", line], queryFn: () => api<PriceHistory>(`/lines/${line}/past-prices`) });
  if (past.isPending) return <p className="text-xs text-muted-foreground">Looking for past prices…</p>;
  if (past.isError) return <ErrorState error={past.error} retry={past.refetch} />;
  const h = past.data;
  if (!h.items.length) return <p className="text-xs text-muted-foreground">No past prices for similar items, so no range is suggested.</p>;
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted-foreground">
        {h.low ? <>Past L1 rates for similar items: mostly <b className="text-foreground">{formatMoney(h.low)} to {formatMoney(h.high)}</b>, middle {formatMoney(h.middle)} (from {h.samples} results)</> : <>Only {h.samples} past L1 {h.samples === 1 ? "rate" : "rates"} for similar items. At least {h.needed} are needed to suggest a range.</>}
      </summary>
      <ul className="mt-1.5 divide-y overflow-hidden rounded-lg border">
        {h.items.map((p) => (
          <li key={p.id} className="flex flex-wrap justify-between gap-x-4 px-3 py-2">
            <span>{p.item_name}, quantity {formatNumber(p.quantity)}<span className="block text-muted-foreground">{[p.organisation, p.state, formatDate(p.decided_on)].filter(Boolean).join(" · ")}</span></span>
            <span className="tabular-nums">Ours: <Known value={formatMoney(p.our_rate)} /> · L1: <Known value={formatMoney(p.l1_rate)} />{p.gap_percent && ` · gap ${formatNumber(p.gap_percent)}%`}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
