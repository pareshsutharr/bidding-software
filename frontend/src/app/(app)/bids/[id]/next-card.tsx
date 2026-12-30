"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Ban, CircleX, Clock3, ExternalLink, Hourglass, Loader2, type LucideIcon, RotateCcw, Trophy } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { ErrorState } from "@/components/common";
import { NotForUs, useNextStep, WAITING } from "@/components/flow";
import { useCan } from "@/components/me";
import { ReasonDialog } from "@/components/reason-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";
import { formatStatus } from "@/lib/format";
import type { BidDetail, Flow } from "@/lib/types";
import { cn } from "@/lib/utils";
import { AddPdf } from "./reader";

/** The one thing to do now, always at the same place. */
export function NextCard({ bid: b, flow: { next }, go }: { bid: BidDetail; flow: Flow; go: (tab: string) => void }) {
  const works = useCan()("work_bids");
  const step = useNextStep();
  const [asking, setAsking] = useState<"no" | "reject" | null>(null);
  const client = useQueryClient();
  const reject = useMutation({
    mutationFn: (reason: string) => api<BidDetail>(`/bids/${b.id}/transition`, { method: "POST", body: { action: "reject", reason, from_status: b.status } }),
    onSuccess: () => { setAsking(null); toast.success("The bid was rejected."); client.invalidateQueries(); },
  });
  if (!next) return <Standing bid={b} />;
  const waits = !!next.waiting;
  const action = next.action;
  const deciding = action === "accept";
  const Icon = next.waiting === "app" ? Loader2 : waits ? Hourglass : ArrowRight;
  return (
    <section aria-label="Next step" className={cn("rounded-xl border p-4 sm:p-5", waits ? "border-amber-200 bg-amber-50/70" : "border-indigo-200 bg-accent")}>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-4">
        <span aria-hidden className={cn("grid size-10 shrink-0 place-items-center rounded-full max-sm:hidden", waits ? "bg-amber-100 text-amber-800" : "bg-primary text-primary-foreground")}><Icon className="size-5" /></span>
        <div className="min-w-0 flex-1 basis-64">
          <p className={cn("text-xs font-semibold", waits ? "text-amber-900" : "text-primary")}>{waits ? WAITING[next.waiting!] : "Next step"}</p>
          <h2 className="text-lg leading-snug font-semibold tracking-tight">{next.title}</h2>
          {next.detail && <p className="text-muted-foreground">{next.detail}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2 max-sm:w-full max-sm:*:flex-1">
          {next.link && <a href={next.link} target="_blank" rel="noopener noreferrer" className={buttonVariants({ variant: "outline", size: "lg" })}>Get it from GeM<ExternalLink aria-hidden /></a>}
          {deciding && works && b.actions.some((a) => a.action === "exclude") && <Button size="lg" variant="outline" onClick={() => setAsking("no")}>Not for us</Button>}
          {deciding && b.actions.some((a) => a.action === "reject") && <Button size="lg" variant="outline" onClick={() => { reject.reset(); setAsking("reject"); }}>Reject</Button>}
          {next.tab === "documents" && works ? <AddPdf id={String(b.id)} label={next.button ?? "Add the PDF"} />
            : next.button && <Button size="lg" variant={waits ? "outline" : "default"} disabled={step.isPending} onClick={() => (action ? step.mutate({ bid: b, action }) : go(next.tab ?? "check"))}>{step.isPending ? "One moment…" : next.button}</Button>}
        </div>
      </div>
      {deciding && b.changed_since_approval && <p className="mt-3 border-t border-indigo-200 pt-3"><button type="button" className="font-medium text-primary underline underline-offset-4" onClick={() => go("versions")}>See what the buyer changed</button></p>}
      {asking === "no" && <NotForUs bid={b} onClose={() => setAsking(null)} />}
      {asking === "reject" && <ReasonDialog title="Reject" description={`${b.bid_number} will not be prepared any further. The team sees your reason.`} required pending={reject.isPending} error={reject.error} onConfirm={(reason) => reject.mutate(reason)} onClose={() => setAsking(null)} />}
    </section>
  );
}

const ENDS: Record<string, [LucideIcon, string, string]> = {
  FILTERED_OUT: [Ban, "This bid is not for us", "text-slate-600"],
  REJECTED: [CircleX, "This bid was rejected", "text-red-700"],
  CANCELLED: [Ban, "The buyer cancelled this bid", "text-slate-600"],
  MISSED: [Clock3, "The closing time passed before we submitted", "text-red-700"],
  WON: [Trophy, "We won this bid", "text-green-700"],
  LOST: [CircleX, "We did not win this bid", "text-slate-600"],
  DISQUALIFIED: [CircleX, "We were disqualified", "text-red-700"],
};

/** There is nothing to do. Says why, and offers the way back if there is one. */
function Standing({ bid: b }: { bid: BidDetail }) {
  const client = useQueryClient();
  const [reopening, setReopening] = useState(false);
  const back = b.actions.find((a) => a.action === "restore" || a.action === "reopen");
  const move = useMutation({
    mutationFn: (reason?: string) => api<BidDetail>(`/bids/${b.id}/transition`, { method: "POST", body: { action: back!.action, reason, from_status: b.status } }),
    onSuccess: (data) => { setReopening(false); toast.success(`This bid is now: ${formatStatus(data.status)}`); client.invalidateQueries(); },
    onError: (e) => { if (!reopening) toast.error(errorText(e)); },
  });
  const closed = b.status === "NEW" && b.closes_at !== null; // an open new bid always has a next step, except for people who only look after settings
  const end = ENDS[b.status] ?? (closed ? [Clock3, "Nobody has accepted this bid", "text-slate-600"] : null);
  if (!end) return null;
  const [Icon, title, tone] = end;
  return (
    <section aria-label="Where this bid stands" className="panel flex flex-wrap items-center gap-x-4 gap-y-3 p-4 sm:p-5">
      <Icon aria-hidden className={cn("size-6 shrink-0", tone)} />
      <div className="min-w-0 flex-1 basis-60">
        <h2 className="text-lg leading-snug font-semibold tracking-tight">{title}</h2>
        {b.decision_reason && <p className="break-words text-muted-foreground">Reason: {b.decision_reason}</p>}
        {back?.blocked_reason && <p className="text-muted-foreground">{back.blocked_reason}</p>}
      </div>
      {back && !back.blocked_reason && <Button variant="outline" size="lg" disabled={move.isPending} onClick={() => { move.reset(); if (back.reason_required) setReopening(true); else move.mutate(undefined); }}><RotateCcw aria-hidden />{back.label}</Button>}
      {move.isError && !reopening && <ErrorState error={move.error} />}
      {reopening && back && <ReasonDialog title={back.label} description="The papers, products and price must be confirmed again." required pending={move.isPending} error={move.error} onConfirm={(reason) => move.mutate(reason)} onClose={() => setReopening(false)} />}
    </section>
  );
}
