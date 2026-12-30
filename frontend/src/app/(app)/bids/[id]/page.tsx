"use client";

import { Tabs as TabsPrimitive } from "@base-ui/react/tabs";
import { useIsFetching, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, History as HistoryIcon, MoreHorizontal, Pencil } from "lucide-react";
import { useParams, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, Deadline, ErrorState, Loading, MockBadge, StatusBadge } from "@/components/common";
import { NotForUs, STEPS } from "@/components/flow";
import { useCan } from "@/components/me";
import { BackLink, isFound } from "@/components/nav";
import { ReasonDialog } from "@/components/reason-dialog";
import { OursBadge, ScoreRing } from "@/components/score";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { api, errorText } from "@/lib/api";
import { formatStatus } from "@/lib/format";
import type { BidAction, BidDetail, Flow, Step, StepKey } from "@/lib/types";
import { cn } from "@/lib/utils";
import { CheckStep } from "./check-step";
import { EditDialog } from "./edit-dialog";
import { HistoryStep } from "./history-step";
import { NextCard } from "./next-card";
import { PapersStep } from "./papers-step";
import { PriceStep } from "./price-step";
import { useFinishedReads } from "./reader";
import { ResultsTab } from "./results-tab";
import { SubmitTab } from "./submit-tab";

type Place = StepKey | "history";
/** What an address can ask for: a step, and a part of it. Links in old emails use the names of the former tabs. */
const PLACES: Record<string, [Place, string?]> = {
  check: ["check"], overview: ["check"], details: ["check", "details"], scoring: ["check", "score"], documents: ["check", "pdf"],
  papers: ["papers"], requirements: ["papers"], package: ["papers", "package"],
  price: ["price"], catalogue: ["price", "products"], rate: ["price", "rate"],
  submit: ["submit"],
  result: ["result"], results: ["result"],
  history: ["history"], versions: ["history"], activity: ["history", "activity"],
};
/** Moves that are not the next step. They are needed now and then, so they sit in the menu. */
const RARE = ["exclude", "reject", "send_back", "start_technical", "correct_result", "reinstate", "withdraw_submission", "cancel"];

export default function BidPage() {
  const { id } = useParams<{ id: string }>();
  const bid = useQuery({ queryKey: ["bid", id], queryFn: () => api<BidDetail>(`/bids/${id}`) });
  const flow = useQuery({ queryKey: ["flow", id], queryFn: () => api<Flow>(`/bids/${id}/flow`), refetchInterval: (q) => (q.state.data?.next?.waiting === "app" || q.state.data?.next?.action === "papers" ? 5000 : 20_000) });
  useFollow(flow.data);
  useFinishedReads(id);
  if (bid.isError) return <ErrorState error={bid.error} retry={bid.refetch} />;
  if (flow.isError) return <ErrorState error={flow.error} retry={flow.refetch} />;
  if (bid.isPending || flow.isPending) return <Loading />;
  return <Bid key={id} bid={bid.data} flow={flow.data} />;
}

/** The app itself and other people also work on a bid. When its steps change, the rest of the page follows without a reload. */
function useFollow(flow: Flow | undefined) {
  const client = useQueryClient();
  const seen = useRef(flow);
  useEffect(() => {
    if (seen.current && flow !== seen.current) client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "flow" }, { cancelRefetch: false });
    seen.current = flow;
  }, [client, flow]);
}

function Bid({ bid: b, flow }: { bid: BidDetail; flow: Flow }) {
  const id = String(b.id);
  const client = useQueryClient();
  const asked = useSearchParams().get("tab") ?? "";
  // Without a wish in the address: where the work is. It stays there when the work moves on.
  const [start] = useState(() => flow.next?.tab ?? flow.steps.findLast((s) => s.state === "now" || s.state === "wait")?.key ?? (flow.steps.every((s) => s.state === "done") ? "result" : "check"));
  const [place, part] = PLACES[asked] ?? PLACES[start] ?? PLACES.check;
  const go = (to: string) => {
    if (to === asked) document.getElementById(`part-${PLACES[to]?.[1] ?? "step"}`)?.scrollIntoView({ block: "start", behavior: "smooth" });
    else window.history.replaceState(null, "", `?tab=${to}`);
  };
  useShown(asked ? part : undefined, asked);
  const saved = (data: BidDetail) => {
    client.setQueryData(["bid", id], data);
    client.invalidateQueries(); // a move also changes the papers, products and price
  };
  const steps = Object.fromEntries(flow.steps.map((s) => [s.key, s])) as Record<StepKey, Step>;

  return (
    <div className="space-y-5">
      <Header bid={b} onSaved={saved} onHistory={() => go("history")} />
      <NextCard bid={b} flow={flow} go={go} />
      <Tabs value={place} onValueChange={(value) => go(String(value))} className="gap-5">
        <TabsPrimitive.List id="part-step" aria-label="Steps of this bid" className="panel grid scroll-mt-20 grid-cols-6 p-1 sm:grid-cols-[repeat(5,minmax(0,1fr))_auto]">
          {(Object.keys(STEPS) as StepKey[]).map((key, i) => <StepTab key={key} number={i + 1} step={steps[key]} />)}
          <TabsPrimitive.Tab value="history" className={cn(tab, "sm:border-l sm:px-4")}><span className="grid size-7 place-items-center rounded-full bg-muted text-muted-foreground"><HistoryIcon aria-hidden className="size-4" /></span><span className="text-[11px] font-medium sm:text-sm">History</span></TabsPrimitive.Tab>
        </TabsPrimitive.List>
        <TabsContent value="check"><CheckStep bid={b} onSaved={saved} /></TabsContent>
        <TabsContent value="papers"><PapersStep id={id} go={go} /></TabsContent>
        <TabsContent value="price"><PriceStep bid={b} go={go} /></TabsContent>
        <TabsContent value="submit"><SubmitTab bid={b} openTab={go} /></TabsContent>
        <TabsContent value="result"><ResultsTab bid={b} /></TabsContent>
        <TabsContent value="history"><HistoryStep bid={b} /></TabsContent>
      </Tabs>
    </div>
  );
}

/** Brings the part that was asked for into view, once everything above it has loaded. */
function useShown(part: string | undefined, asked: string) {
  const loading = useIsFetching() > 0;
  const done = useRef("");
  useEffect(() => {
    if (!part) done.current = "";
    if (!part || loading || done.current === asked) return;
    done.current = asked;
    document.getElementById(`part-${part}`)?.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [part, loading, asked]);
}

const tab = "group/step flex flex-col items-center gap-1 rounded-lg px-1 py-2 text-center text-muted-foreground outline-none transition-colors hover:bg-muted/70 focus-visible:ring-3 focus-visible:ring-ring/50 data-active:bg-accent data-active:text-primary sm:flex-row sm:gap-2.5 sm:px-3 sm:text-left";
const DOTS: Record<Step["state"], string> = { done: "bg-green-600 text-white", now: "bg-primary text-primary-foreground", wait: "bg-amber-100 text-amber-900", later: "bg-slate-100 text-slate-600 group-data-active/step:bg-card" };

function StepTab({ number, step: s }: { number: number; step: Step }) {
  return (
    <TabsPrimitive.Tab value={s.key} className={tab}>
      <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-full text-xs font-semibold", DOTS[s.state])}>{s.state === "done" ? <Check className="size-4" /> : number}</span>
      <span className="min-w-0">
        <span className="block text-[11px] font-medium text-foreground group-data-active/step:text-primary sm:text-sm">{STEPS[s.key]}</span>
        {s.note && <span className="hidden truncate text-xs text-muted-foreground lg:block">{s.note}</span>}
      </span>
    </TabsPrimitive.Tab>
  );
}

const LONG_TITLE = 120; // about two lines. Some buyers put 40 items in it

function Header({ bid: b, onSaved, onHistory }: { bid: BidDetail; onSaved: (bid: BidDetail) => void; onHistory: () => void }) {
  const client = useQueryClient();
  const can = useCan();
  const [wholeTitle, setWholeTitle] = useState(false);
  const [asking, setAsking] = useState<BidAction | null>(null);
  const [editing, setEditing] = useState(false);
  const [declining, setDeclining] = useState(false);
  const move = useMutation({
    mutationFn: ({ action, reason }: { action: string; reason?: string }) => api<BidDetail>(`/bids/${b.id}/transition`, { method: "POST", body: { action, reason, from_status: b.status } }),
    onSuccess: (data) => {
      onSaved(data);
      setAsking(null);
      toast.success(`This bid is now: ${formatStatus(data.status)}`);
    },
    onError: (e) => {
      client.invalidateQueries({ queryKey: ["bid", String(b.id)] });
      if (!asking) toast.error(errorText(e));
    },
  });
  const moves = RARE.flatMap((key) => b.actions.find((a) => a.action === key && !a.blocked_reason) ?? []);
  return (
    <header>
      {isFound(b.status) ? <BackLink href={b.status === "NEW" ? "/inbox" : b.status === "CANCELLED" ? "/bids?closing=all" : "/rejected"}>{b.status === "NEW" ? "New bids" : b.status === "CANCELLED" ? "All bids" : "Not for us"}</BackLink> : <BackLink href="/my-tenders">My bids</BackLink>}
      <div className="flex flex-wrap items-start gap-x-6 gap-y-4">
        <div className="min-w-0 flex-1 basis-80">
          <p className="flex flex-wrap items-center gap-2 text-muted-foreground"><StatusBadge status={b.status} />{b.priority && <Chip tone={b.priority === "high" ? "red" : b.priority === "medium" ? "amber" : "slate"} className="capitalize">{b.priority} priority</Chip>}<OursBadge show={b.only_our_products} /><span className="tabular-nums">{b.bid_number}</span>{b.is_mock && <MockBadge />}</p>
          <h1 className={cn("mt-2 text-xl font-semibold tracking-tight break-words sm:text-2xl", !wholeTitle && "line-clamp-2")}>{b.title ?? "Item not known"}</h1>
          {(b.title?.length ?? 0) > LONG_TITLE && <button type="button" className="text-xs text-primary underline" aria-expanded={wholeTitle} onClick={() => setWholeTitle(!wholeTitle)}>{wholeTitle ? "Show less" : "Show the whole title"}</button>}
          <p className="mt-1 text-muted-foreground">{[b.organisation ?? b.ministry ?? "Buyer not known", b.city, b.state].filter(Boolean).join(" · ")}</p>
        </div>
        <div className="flex items-center gap-4 max-sm:w-full">
          <ScoreRing total={b.score_total} level={b.score_level} />
          <div className="max-sm:flex-1"><span className="block text-xs text-muted-foreground">Closing</span><Deadline at={b.closes_at} /></div>
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button variant="outline" aria-label="More actions" />}><MoreHorizontal aria-hidden />More</DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-60">
              {can("work_bids") && <DropdownMenuItem onClick={() => setEditing(true)}><Pencil />Edit details</DropdownMenuItem>}
              <DropdownMenuItem onClick={onHistory}><HistoryIcon />History</DropdownMenuItem>
              {moves.length > 0 && <div role="separator" className="my-1 border-t" />}
              {moves.map((a) => <DropdownMenuItem key={a.action} onClick={() => { move.reset(); if (a.action === "exclude") setDeclining(true); else setAsking(a); }}>{a.label}</DropdownMenuItem>)}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
      {asking && (
        <ReasonDialog
          title={asking.label}
          description={`${b.bid_number} will move to: ${formatStatus(asking.to_status)}.`}
          required={asking.reason_required}
          pending={move.isPending}
          error={move.error}
          onConfirm={(reason) => move.mutate({ action: asking.action, reason })}
          onClose={() => setAsking(null)}
        />
      )}
      {declining && <NotForUs bid={b} onClose={() => setDeclining(false)} />}
      {editing && <EditDialog bid={b} onClose={() => setEditing(false)} onSaved={onSaved} />}
    </header>
  );
}
