"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, Fold, Known, Loading, Notice, Section } from "@/components/common";
import { moneyInput, read } from "@/components/field";
import { useCan } from "@/components/me";
import { ReasonDialog } from "@/components/reason-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { formatDate, formatDateTime, formatMoney, formatNumber, isMore, isSame, totalOf } from "@/lib/format";
import type { BidCosts, BidDetail, BidRates, Flow, PriceHistory, RateVersion } from "@/lib/types";
import { Auction, CostFields, costsBody, LIMITS, MarginTable, plainNumber, useCosts } from "./costs";
import { HelpState, LineHelp, usePriceHelp } from "./price-help";
import { Products } from "./products";

/** What we offer for each item, and for how much. */
export function PriceStep({ bid, go }: { bid: BidDetail; go: (tab: string) => void }) {
  return (
    <div className="space-y-5">
      <Products id={String(bid.id)} />
      <div id="part-rate" className="scroll-mt-20 space-y-5"><Price bid={bid} go={go} /></div>
    </div>
  );
}

function Price({ bid, go }: { bid: BidDetail; go: (tab: string) => void }) {
  const id = String(bid.id);
  const can = useCan();
  const boss = can("view_costs") && can("decide_bids"); // the server never sends a cost or a limit to anyone else
  const rates = useQuery({ queryKey: ["bid-rates", id], queryFn: () => api<BidRates>(`/bids/${id}/rates`) });
  const costs = useCosts(id, can("view_costs"));
  const flow = useQuery({ queryKey: ["flow", id], queryFn: () => api<Flow>(`/bids/${id}/flow`) });
  if (rates.isError) return <ErrorState error={rates.error} retry={rates.refetch} />;
  if (costs.isError) return <ErrorState error={costs.error} retry={costs.refetch} />;
  if (rates.isPending || (can("view_costs") && costs.isPending)) return <Loading rows={3} />;
  const d = rates.data;
  if (!d.lines.length && !d.versions.length) return null;
  const latest = d.versions[0];
  const papersReady = flow.data?.steps.find((s) => s.key === "papers")?.state === "done";
  const waits = !boss && bid.status === "RATE_PENDING" && latest && latest.decision !== "rejected" && !d.outdated;
  const form = !d.blocked && can("work_bids") && <PriceForm key={`${latest?.id}-${d.lines.map((l) => l.id).join()}`} bid={bid} rates={d} costs={boss ? costs.data : undefined} papersReady={papersReady} go={go} inside={waits} />;
  return (
    <>
      {d.outdated && !d.approved && <Notice>The items changed after this price was entered. Enter the price again.</Notice>}
      {d.above_estimate && <Notice>Our total is above the buyer&apos;s estimated value.</Notice>}
      {latest?.decision === "rejected" && <Notice tone="red">{latest.decided_by} asks for a new price: {latest.decision_note}</Notice>}
      {(d.approved || waits || (d.blocked && latest)) && <Latest version={latest} approved={d.approved} />}
      {d.blocked && !d.approved && <p className="text-muted-foreground">{d.blocked}</p>}
      {waits ? <Fold title="Change the price" note="The manager is asked again with the new price.">{form}</Fold> : form}
      {costs.data && (d.blocked ? costs.data.missing.length === 0 : true) && <MarginTable costs={costs.data} go={go} />}
      {costs.data && latest && <Auction id={id} />}
      {d.versions.length > 1 && (
        <Fold title="Earlier prices" note={`${d.versions.length - 1} before this one`}><div className="divide-y">
          {d.versions.slice(1).map((v) => <details key={v.id}><summary className="cursor-pointer px-5 py-3.5 hover:bg-muted/40"><VersionTitle version={v} approved={false} /></summary><VersionLines version={v} /></details>)}
        </div></Fold>
      )}
    </>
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
            <span className="min-w-0 flex-1 basis-56 break-words">{n + 1}. {l.title}{l.product && l.product !== l.title && <span className="block text-xs text-muted-foreground">{l.product}</span>}</span>
            <span className="tabular-nums">{formatNumber(l.quantity)} {l.unit} × {formatMoney(l.rate)} = <b>{formatMoney(l.amount)}</b></span>
          </li>
        ))}
      </ul>
      {(v.note || v.decision_note) && <div className="border-t px-5 py-3.5">{v.note && <p>Note: {v.note}</p>}{v.decision_note && <p className="text-red-800">{v.decided_by}: {v.decision_note}</p>}</div>}
    </div>
  );
}

function Latest({ version: v, approved }: { version: RateVersion; approved: boolean }) {
  return (
    <section aria-label="Our price" className="panel overflow-hidden">
      <p className="px-5 py-4"><VersionTitle version={v} approved={approved} /></p>
      <VersionLines version={v} />
      {approved && <p className="border-t bg-green-50 px-5 py-3.5 text-green-800">Approved by {v.decided_by}, {formatDateTime(v.decided_at)}. Enter these rates on GeM yourself.</p>}
    </section>
  );
}

type Limits = Record<number, { floor_rate: string; ceiling_rate: string }>;
const clean = (value: string | undefined) => (value ?? "").replaceAll(",", "").trim();

/** One table for everything about the price. A manager also sets the limits here, and approves with the same press. */
function PriceForm({ bid, rates: d, costs, papersReady, go, inside }: { bid: BidDetail; rates: BidRates; costs?: BidCosts; papersReady: boolean; go: (tab: string) => void; inside?: boolean }) {
  const client = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const [asking, setAsking] = useState<"approve" | "reject" | null>(null);
  const latest = d.versions[0];
  const [values, setValues] = useState<Record<number, string>>(() => Object.fromEntries(d.lines.map((l) => [l.id, plainNumber(latest?.lines.find((x) => x.line_id === l.id)?.rate ?? null)])));
  const [limits, setLimits] = useState<Limits>(() => Object.fromEntries((costs?.lines ?? []).map((l) => [l.line_id, { floor_rate: plainNumber(l.floor_rate), ceiling_rate: plainNumber(l.ceiling_rate) }])));

  const boss = costs !== undefined;
  const help = usePriceHelp(bid.id, boss);
  const pending = bid.status === "RATE_PENDING";
  const total = totalOf(d.lines.map((l) => ({ quantity: l.quantity, rate: clean(values[l.id]) })));
  const some = d.lines.some((l) => clean(values[l.id]));
  const old = latest && latest.decision !== "rejected" && !d.outdated && d.lines.every((l) => isSame(clean(values[l.id]), latest.lines.find((x) => x.line_id === l.id)?.rate ?? ""));
  const limited = d.lines.every((l) => LIMITS.every(([key]) => clean(limits[l.id]?.[key])));
  const outside = d.lines.flatMap((l, n) => {
    const [rate, low, high] = [clean(values[l.id]), clean(limits[l.id]?.floor_rate), clean(limits[l.id]?.ceiling_rate)];
    return isMore(low, rate) ? [`Item ${n + 1} is below your lowest rate`] : isMore(rate, high) ? [`Item ${n + 1} is above your highest rate`] : [];
  });
  const open = !total ? "Enter our rate for every item." : !limited ? "Set your lowest and highest rate for every item." : null;

  const save = useMutation({
    mutationFn: async ({ data, approve, reason }: { data: FormData; approve?: boolean; reason?: string }) => {
      if (costs) await api(`/bids/${bid.id}/costs`, { method: "PUT", body: costsBody(data, costs) });
      let now = d;
      const body = { note: read(data, "note"), send: !boss && papersReady, rates: d.lines.map((l) => ({ line_id: l.id, rate: clean(values[l.id]) })) };
      if (total && !old) now = await api<BidRates>(`/bids/${bid.id}/rates`, { method: "POST", body });
      else if (body.send && !pending) await api(`/bids/${bid.id}/transition`, { method: "POST", body: { action: "request_rate", from_status: bid.status } });
      if (approve) await api(`/bids/${bid.id}/rates/${now.versions[0].id}/approve`, { method: "POST", body: { override_reason: reason } });
    },
    onSuccess: (_, { approve }) => {
      setAsking(null);
      toast.success(approve ? "Price approved. The bid is ready to submit." : !boss && (papersReady || pending) ? "The price was sent to the manager." : total ? "Price saved." : "Saved.");
    },
    onSettled: () => client.invalidateQueries(),
  });
  const reject = useMutation({
    mutationFn: (reason: string) => api(`/bids/${bid.id}/rates/${latest.id}/reject`, { method: "POST", body: { reason } }),
    onSuccess: () => { setAsking(null); client.invalidateQueries(); toast.success("The team is asked for a new price."); },
  });
  const approve = (reason?: string) => {
    if (!form.current?.reportValidity()) return;
    if (outside.length && !reason) { save.reset(); return setAsking("approve"); }
    save.mutate({ data: new FormData(form.current), approve: true, reason });
  };
  const saveText = boss ? "Save without approving" : pending ? "Send the new price" : papersReady ? (old ? "Send to the manager" : "Save and send to the manager") : "Save the price";

  const body = (
    <form ref={form} onSubmit={(e) => { e.preventDefault(); save.mutate({ data: new FormData(e.currentTarget) }); }}>
      {boss && latest && pending && <p className="border-b bg-muted/40 px-5 py-3">Proposed by <b>{latest.created_by}</b>, {formatDateTime(latest.created_at)}{latest.note && <span className="block">Note: {latest.note}</span>}</p>}
      {boss && <HelpState help={help.data} error={help.error} />}
      <ol className="divide-y">
        {d.lines.map((l, n) => {
          const found = (help.data?.floor || help.data?.ceiling) && help.data.lines.find((x) => x.line_id === l.id);
          const amount = totalOf([{ quantity: l.quantity, rate: clean(values[l.id]) }]);
          return (
            <li key={l.id} className="grid gap-x-6 gap-y-3 px-5 py-4 lg:grid-cols-[minmax(0,1fr)_auto]">
              <div className="min-w-0 space-y-1">
                <p className="font-medium break-words">{n + 1}. {l.title}</p>
                <p className="text-xs text-muted-foreground">Quantity <Known value={formatNumber(l.quantity)} /> {l.unit}{l.product && l.product !== l.title && ` · ${l.product}`}</p>
                <PastPrices line={l.id} />
                {found && help.data && <LineHelp help={found} all={help.data} quantity={l.quantity} limits={limits[l.id] ?? {}} fill={(some) => setLimits((now) => ({ ...now, [l.id]: { ...now[l.id], ...some } }))} />}
              </div>
              <div className="flex flex-wrap items-start gap-3">
                <div className="w-32 space-y-1 max-sm:flex-1">
                  <Label htmlFor={`rate-${l.id}`} className="text-xs">Our rate (₹)</Label>
                  <Input id={`rate-${l.id}`} className="text-right font-medium tabular-nums" required={!boss || some} {...moneyInput} value={values[l.id] ?? ""} onChange={(e) => setValues({ ...values, [l.id]: e.target.value })} />
                </div>
                {boss && LIMITS.map(([key, label]) => (
                  <div key={key} className="w-28 space-y-1 max-sm:flex-1">
                    <Label htmlFor={`${key}-${l.id}`} className="text-xs text-muted-foreground">{label}</Label>
                    <Input id={`${key}-${l.id}`} name={`${key}-${l.id}`} className="text-right tabular-nums" {...moneyInput} value={limits[l.id]?.[key] ?? ""} onChange={(e) => setLimits({ ...limits, [l.id]: { ...limits[l.id], [key]: e.target.value } })} />
                  </div>
                ))}
                <div className="w-32 space-y-1 text-right max-sm:w-full"><span className="text-xs text-muted-foreground">Amount</span><p className="leading-8 font-medium tabular-nums">{amount ? formatMoney(amount) : <span className="font-normal text-muted-foreground">–</span>}</p></div>
              </div>
            </li>
          );
        })}
      </ol>
      {costs && <CostFields costs={costs} />}
      <div className="space-y-4 border-t bg-muted/40 px-5 py-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
          {boss && !limited && total ? <p className="text-muted-foreground">Only managers see the lowest and highest rate. <button type="button" className="font-medium text-primary underline underline-offset-4" onClick={() => setLimits(Object.fromEntries(d.lines.map((l) => [l.id, { floor_rate: clean(limits[l.id]?.floor_rate) || clean(values[l.id]), ceiling_rate: clean(limits[l.id]?.ceiling_rate) || clean(values[l.id]) }])))}>Use our rate for both</button></p> : <span />}
          <p className="text-base">Total: <b className="tabular-nums">{total ? formatMoney(total) : "enter every rate"}</b></p>
        </div>
        {outside.length > 0 && <p className="font-medium text-red-700">{outside.join(". ")}.</p>}
        {!boss && !old && <div className="space-y-1"><Label htmlFor="rate-note">Note for the manager (optional)</Label><Textarea id="rate-note" name="note" rows={2} maxLength={2000} /></div>}
        {save.isError && !asking && <ErrorState error={save.error} />}
        <div className="flex flex-wrap items-center gap-2 max-sm:*:w-full">
          {boss && <Button type="button" size="lg" disabled={!papersReady || !!open || save.isPending} onClick={() => approve()}>{save.isPending ? "One moment…" : `${old || !total ? "Approve" : "Save and approve"}${total ? ` ${formatMoney(total)}` : ""}`}</Button>}
          <Button type="submit" size="lg" variant={boss ? "outline" : "default"} disabled={save.isPending || (!boss && old && (pending || !papersReady))}>{saveText}</Button>
          {boss && pending && latest && latest.decision !== "rejected" && <Button type="button" size="lg" variant="outline" disabled={save.isPending} onClick={() => { reject.reset(); setAsking("reject"); }}>Ask for a new price</Button>}
        </div>
        {!papersReady ? <p className="text-xs text-muted-foreground">{boss ? "You can approve the price once the papers are ready." : "Once the papers are ready, you can send the price to the manager."} <button type="button" className="font-medium text-primary underline underline-offset-4" onClick={() => go("papers")}>Open the papers</button></p>
          : boss && open && <p className="text-xs text-muted-foreground">To approve: {open}</p>}
      </div>
    </form>
  );
  return (
    <>
      {inside ? body : <Section title={boss && pending ? "Approve the price" : "Our price"} label="Our price" description="For one unit, with GST and everything the buyer expects, such as delivery.">{body}</Section>}
      {asking && (
        <ReasonDialog
          title={asking === "approve" ? "Approve outside the limits" : "Ask for a new price"}
          description={asking === "approve" ? `${outside.join(". ")}. Only managers can see this reason.` : "Everyone on the team can read this. Do not write costs, margins or your limits here."}
          required
          pending={save.isPending || reject.isPending}
          error={asking === "approve" ? save.error : reject.error}
          onConfirm={(reason) => (asking === "approve" ? approve(reason) : reject.mutate(reason))}
          onClose={() => setAsking(null)}
        />
      )}
    </>
  );
}

/** What similar items went for. A range is given only when there are enough results. */
function PastPrices({ line }: { line: number }) {
  const past = useQuery({ queryKey: ["line-history", line], queryFn: () => api<PriceHistory>(`/lines/${line}/past-prices`) });
  if (past.isError) return <ErrorState error={past.error} retry={past.refetch} />;
  if (!past.data?.items.length) return null;
  const h = past.data;
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted-foreground">
        {h.low ? <>Similar items were won at <b className="text-foreground">{formatMoney(h.low)} to {formatMoney(h.high)}</b>, middle {formatMoney(h.middle)} (from {h.samples} results)</> : <>Only {h.samples} past {h.samples === 1 ? "price" : "prices"} for similar items. At least {h.needed} are needed to suggest a range.</>}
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
