"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Deadline, Known, MockBadge } from "@/components/common";
import { useCan } from "@/components/me";
import { ReasonDialog } from "@/components/reason-dialog";
import { MatchReasons, OursBadge, ScoreRing } from "@/components/score";
import { Button, buttonVariants } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { BidDetail, BidRow, Next, Step, StepKey, WorkItem } from "@/lib/types";
import { cn } from "@/lib/utils";

export const STEPS: Record<StepKey, string> = { check: "Check", papers: "Papers", price: "Price", submit: "Submit", result: "Result" };
const BARS: Record<Step["state"], string> = { done: "bg-green-600", now: "bg-primary", wait: "bg-amber-500", later: "bg-slate-200" };
const SAID: Record<Step["state"], string> = { done: "done", now: "to do now", wait: "waiting", later: "later" };
export const WAITING = { manager: "Waiting for a manager", buyer: "Waiting for the buyer", app: "The app is working on it" } as const;

/** The five steps of a bid, small enough for a row. */
export function MiniSteps({ steps }: { steps: Step[] }) {
  return (
    <ol aria-label="Steps" className="grid max-w-sm grid-cols-5 gap-1.5">
      {steps.map((s) => (
        <li key={s.key} title={s.note || undefined} className="min-w-0">
          <span aria-hidden className={cn("block h-1 rounded-full", BARS[s.state])} />
          <span className={cn("mt-1 block truncate text-[11px] leading-4", s.state === "later" ? "text-muted-foreground" : "font-medium")}>{STEPS[s.key]}<span className="sr-only">: {SAID[s.state]}</span></span>
        </li>
      ))}
    </ol>
  );
}

/** Does the next step of a bid with one press. */
export function useNextStep() {
  const client = useQueryClient();
  const router = useRouter();
  return useMutation({
    mutationFn: ({ bid, action, note }: { bid: BidRow; action: NonNullable<Next["action"]>; note?: string }): Promise<unknown> => {
      const send = (path: string, body?: unknown) => api(`/bids/${bid.id}${path}`, { method: "POST", body });
      if (action === "accept") return send("/accept", { note });
      if (action === "request_rate") return send("/transition", { action, from_status: bid.status });
      return send(action === "papers" ? "/packages" : "/catalogue/complete");
    },
    onSuccess: (data, { bid, action }) => {
      client.invalidateQueries();
      if (action === "accept") {
        const waiting = (data as BidDetail).status === "GO_PENDING";
        toast.success(`${bid.bid_number} accepted.`, {
          description: waiting ? "The managers are asked to approve it." : "It is now under My bids.",
          action: window.location.pathname === `/bids/${bid.id}` ? undefined : { label: "Open", onClick: () => router.push(`/bids/${bid.id}`) },
        });
      } else toast.success({ request_rate: "Sent to the manager.", papers: "The papers are ready.", products: "The products are settled." }[action]);
    },
    onError: (e) => {
      client.invalidateQueries();
      toast.error(errorText(e));
    },
  });
}

export const REASONS = ["Not our product", "Too big for us", "Too small for us", "We do not meet the terms", "Too little time", "Too far away"] as const;

/** Asks why, and puts the bid away. It can be brought back at any time. */
export function NotForUs({ bid, onClose }: { bid: BidRow; onClose: () => void }) {
  const client = useQueryClient();
  const move = (action: string, from_status: string, reason?: string) => api<BidDetail>(`/bids/${bid.id}/transition`, { method: "POST", body: { action, reason, from_status } });
  const undo = () => move("restore", "FILTERED_OUT").then(() => { toast.success(`${bid.bid_number} is back.`); client.invalidateQueries(); }, (e) => toast.error(errorText(e)));
  const put = useMutation({
    mutationFn: (reason: string) => move("exclude", bid.status, reason),
    onSuccess: () => {
      client.invalidateQueries();
      toast.success(`${bid.bid_number} moved to Not for us.`, { action: { label: "Undo", onClick: undo } });
      onClose();
    },
  });
  return <ReasonDialog title="Not for us" description={`Why is ${bid.bid_number} not for us? You can bring it back later.`} quick={REASONS} required pending={put.isPending} error={put.error} onConfirm={(reason) => put.mutate(reason)} onClose={onClose} />;
}

const about = (b: BidRow) => b.organisation ?? b.ministry ?? "Buyer not known";
const title = "font-medium hover:text-primary hover:underline";

/** A bid nobody has decided on yet, with the two answers. */
export function NewBid({ bid: b, short }: { bid: BidRow; short?: boolean }) {
  const can = useCan()("work_bids");
  const step = useNextStep();
  const [declining, setDeclining] = useState(false);
  return (
    <li className={cn("grid gap-x-6 gap-y-3 px-4 py-4 transition-colors hover:bg-muted/40 sm:px-5", short ? "md:grid-cols-[minmax(0,1fr)_auto] md:items-center" : "lg:grid-cols-[minmax(0,1fr)_9rem_11.5rem_auto] lg:items-center")}>
      <div className="flex min-w-0 gap-4">
        <ScoreRing total={b.score_total} level={b.score_level} />
        <div className="min-w-0 space-y-1">
          <Link href={`/bids/${b.id}`} className={cn(title, "line-clamp-2")}>{b.title ?? "Item not known"}</Link>
          <p className="text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} · {about(b)}</p>
          {short ? <div className="flex flex-wrap items-center gap-x-3 gap-y-1"><Deadline at={b.closes_at} short /><OursBadge show={b.only_our_products} /></div>
            : <div className="flex flex-wrap items-center gap-1"><OursBadge show={b.only_our_products} /><MatchReasons reasons={b.match_reasons} /></div>}
        </div>
      </div>
      {!short && <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs"><dt className="text-muted-foreground">Quantity</dt><dd><Known value={formatNumber(b.quantity)} /></dd><dt className="text-muted-foreground">Value</dt><dd><Known value={formatMoney(b.estimated_value)} /></dd></dl>}
      {!short && <Deadline at={b.closes_at} />}
      {can && (
        <div className="flex gap-2 max-md:*:flex-1">
          <Button disabled={step.isPending || step.isSuccess} aria-label={`Accept ${b.bid_number}`} onClick={() => step.mutate({ bid: b, action: "accept" })}><Check aria-hidden />Accept</Button>
          <Button variant="outline" disabled={step.isPending || step.isSuccess} aria-label={`Not for us: ${b.bid_number}`} onClick={() => setDeclining(true)}><X aria-hidden />Not for us</Button>
        </div>
      )}
      {declining && <NotForUs bid={b} onClose={() => setDeclining(false)} />}
    </li>
  );
}

/** A bid we work on, how far it is, and the one thing to do now. */
export function WorkRow({ item: { bid: b, steps, next } }: { item: WorkItem }) {
  const step = useNextStep();
  const waits = !!next?.waiting;
  // Some answers need a look at the bid first, so the button only opens it.
  const direct = next?.action === "request_rate" || (next?.action === "accept" && !b.changed_since_approval) ? next.action : null;
  const label = `${next?.button}: ${b.bid_number}`;
  const look = waits ? "outline" : "default";
  return (
    <li className="grid gap-x-6 gap-y-3 px-4 py-4 transition-colors hover:bg-muted/40 sm:px-5 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_11.5rem] lg:items-center">
      <div className="min-w-0 space-y-2">
        <div>
          <Link href={`/bids/${b.id}`} className={cn(title, "line-clamp-1")}>{b.title ?? "Item not known"}</Link>
          <p className="text-xs text-muted-foreground">{b.bid_number} {b.is_mock && <MockBadge />} · {about(b)}{b.owner && ` · ${b.owner.name}`}</p>
        </div>
        <MiniSteps steps={steps} />
      </div>
      <div className="min-w-0">
        {next && <p className={waits ? "text-muted-foreground" : "font-medium"}>{next.title}</p>}
        {next?.detail && <p className="line-clamp-2 text-xs text-muted-foreground">{next.detail}</p>}
        <Deadline at={b.closes_at} short className="mt-1 text-xs" />
      </div>
      <div className="flex lg:justify-end">
        {next?.button && (direct
          ? <Button className="max-lg:w-full" variant={look} disabled={step.isPending} aria-label={label} onClick={() => step.mutate({ bid: b, action: direct })}>{next.button}</Button>
          : <Link href={`/bids/${b.id}${next.tab ? `?tab=${next.tab}` : ""}`} aria-label={label} className={cn(buttonVariants({ variant: look }), "max-lg:w-full")}>{next.button}</Link>)}
        {waits && !next?.button && <Chip dot tone="amber">{WAITING[next!.waiting!]}</Chip>}
      </div>
    </li>
  );
}
