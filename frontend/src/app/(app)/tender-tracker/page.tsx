"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, CircleCheckBig, ClipboardCheck, FilePen, Hourglass, IndianRupee, Loader2, type LucideIcon, RefreshCw, Send, Trophy } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect } from "react";
import { toast } from "sonner";
import { ErrorState, Loading, Notice, PageHeader, useMinute } from "@/components/common";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatNumber, timeAgo } from "@/lib/format";
import { CATEGORY, type Category, type Tracker } from "@/lib/tracker";
import { cn } from "@/lib/utils";
import { TenderList } from "./tender-list";
import { UpdateLog } from "./update-log";

const TILES: [Category, LucideIcon, string, string][] = [
  ["preparing", FilePen, "bg-slate-100 text-slate-600", "Open for bidding"],
  ["submitted", Send, "bg-indigo-50 text-indigo-600", "Open for bidding"],
  ["awaiting", Hourglass, "bg-amber-50 text-amber-700", "Bidding closed"],
  ["technical", ClipboardCheck, "bg-sky-50 text-sky-700", "Buyer checks papers"],
  ["financial", IndianRupee, "bg-sky-50 text-sky-700", "Buyer compares prices"],
  ["awarded", Trophy, "bg-green-50 text-green-700", "To us or another bidder"],
];
const isShow = (value: string | null): value is Category | "participated" => value === "participated" || (!!value && value in CATEGORY);

export default function TenderTrackerPage() {
  const client = useQueryClient();
  const router = useRouter();
  const params = useSearchParams();
  const can = useCan();
  const asked = params.get("show");
  const show = isShow(asked) ? asked : null;
  const tab = params.get("tab") === "log" ? "log" : "tenders";
  const go = (next: { tab?: string; show?: string | null }) => {
    const to = new URLSearchParams();
    const [toTab, toShow] = [next.tab ?? tab, next.show === undefined ? show : next.show];
    if (toTab === "log") to.set("tab", "log");
    if (toShow) to.set("show", toShow);
    router.replace(to.size ? `/tender-tracker?${to}` : "/tender-tracker", { scroll: false });
  };

  const tracker = useQuery({
    queryKey: ["tracker", "summary"],
    queryFn: () => api<Tracker>("/tender-tracker"),
    refetchInterval: (q) => (q.state.data?.running ? 3000 : 60_000),
  });
  // The lists are loaded again as an update goes on, and once more when it ends.
  const run = tracker.data?.running;
  const progress = run ? `${run.id}:${run.checked + run.failed}` : "";
  useEffect(() => {
    if (!progress) return;
    const refresh = () => client.invalidateQueries({ predicate: (q) => q.queryKey[0] === "tracker" && q.queryKey[1] !== "summary" });
    refresh();
    return () => void refresh();
  }, [progress, client]);
  const start = useMutation({
    mutationFn: () => api<Tracker>("/tender-tracker/update", { method: "POST" }),
    onSuccess: (data) => client.setQueryData(["tracker", "summary"], data),
    onError: (e) => toast.error(errorText(e)),
  });

  if (tracker.isPending) return <Loading />;
  if (tracker.isError) return <ErrorState error={tracker.error} retry={tracker.refetch} />;
  const { counts, participated, last, running, stalled, to_check } = tracker.data;
  return (
    <>
      <PageHeader title="Tender Tracker" description="Where every bid you took part in stands on GeM.">
        {can("work_bids") && (
          <Button disabled={start.isPending || !!running} onClick={() => start.mutate()}>
            {running ? <Loader2 aria-hidden className="animate-spin" /> : <RefreshCw aria-hidden />}{running ? "Updating…" : "Update Status"}
          </Button>
        )}
      </PageHeader>

      <div className="mb-5 space-y-3">
        <LastUpdate tracker={tracker.data} />
        {stalled && <Notice>The update is not moving. It needs the computer that runs the app to be on, with the newest version of the app. It goes on by itself after that.</Notice>}
        {!running && last && last.status !== "succeeded" && (
          <Notice tone={last.status === "failed" ? "red" : "amber"}>
            The last update was not complete. {last.message || `${formatNumber(last.failed + last.skipped)} of ${formatNumber(last.total)} bids could not be checked.`}{" "}
            <button type="button" className="font-medium underline underline-offset-4" onClick={() => go({ tab: "log" })}>See the update log</button>
          </Notice>
        )}
      </div>

      <section aria-label="Stages" className="mb-6 grid gap-3 lg:grid-cols-[13rem_minmax(0,1fr)]">
        <Tile label="Total Participated" value={participated} note="Submitted, up to awarded" icon={CircleCheckBig} color="bg-primary text-primary-foreground" on={show === "participated"} onPress={() => go({ tab: "tenders", show: show === "participated" ? null : "participated" })} />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
          {TILES.map(([key, icon, color, note]) => (
            <Tile key={key} label={CATEGORY[key]} value={counts[key]} note={note} icon={icon} color={color} on={show === key} onPress={() => go({ tab: "tenders", show: show === key ? null : key })} />
          ))}
        </div>
        {counts.cancelled > 0 && (
          <button type="button" aria-pressed={show === "cancelled"} className="flex items-center gap-1.5 justify-self-start rounded text-xs text-muted-foreground hover:text-foreground hover:underline lg:col-start-2" onClick={() => go({ tab: "tenders", show: show === "cancelled" ? null : "cancelled" })}>
            <Ban aria-hidden className="size-3.5" />{formatNumber(counts.cancelled)} submitted {counts.cancelled === 1 ? "bid was" : "bids were"} cancelled by the buyer, and not counted
          </button>
        )}
      </section>

      <Tabs value={tab} onValueChange={(value) => go({ tab: String(value) })}>
        <TabsList><TabsTrigger value="tenders">Tenders</TabsTrigger><TabsTrigger value="log">Update log</TabsTrigger></TabsList>
        <TabsContent value="tenders" className="pt-2"><TenderList key={show ?? ""} show={show} onAll={() => go({ show: null })} /></TabsContent>
        <TabsContent value="log" className="pt-2"><UpdateLog settings={tracker.data.settings} toCheck={to_check} /></TabsContent>
      </Tabs>
    </>
  );
}

function LastUpdate({ tracker: { last, running, to_check, settings } }: { tracker: Tracker }) {
  const now = useMinute() * 60_000;
  const plan = settings.daily ? "Updated by itself every day at 9:00." : "The daily update is turned off.";
  return (
    <p aria-live="polite" className="text-muted-foreground">
      {running ? <>Checking GeM: <b className="font-medium text-foreground">{formatNumber(running.checked + running.failed)} of {formatNumber(running.total)}</b> done. You can leave this page.</>
        : last?.finished_at ? <>Last update <span className="font-medium text-foreground" title={formatDateTime(last.finished_at)}>{timeAgo(last.finished_at, now)}</span>, {last.daily ? "by itself" : `by ${last.started_by ?? "someone"}`}. {plan}</>
        : <>Not updated yet. {plan}</>}
      {!running && ` ${to_check === 0 ? "No bid needs a check now." : `${formatNumber(to_check)} ${to_check === 1 ? "bid is" : "bids are"} followed on GeM.`}`}
    </p>
  );
}

/** One count. Pressing it shows only those bids, and pressing it again shows all. */
function Tile({ label, value, note, icon: Icon, color, on, onPress }: { label: string; value: number; note: string; icon: LucideIcon; color: string; on: boolean; onPress: () => void }) {
  return (
    <button type="button" aria-pressed={on} aria-label={`${label}: ${formatNumber(value)}`} onClick={onPress} className={cn("panel flex min-w-0 flex-col p-4 text-left outline-none transition-shadow hover:shadow-md focus-visible:ring-3 focus-visible:ring-ring/50", on && "border-primary ring-1 ring-primary")}>
      <span className="flex w-full items-start justify-between gap-2">
        <span className="text-xs leading-4 text-muted-foreground">{label}</span>
        <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-lg", color)}><Icon className="size-4" /></span>
      </span>
      <span className="mt-1 text-2xl font-semibold tracking-tight tabular-nums">{formatNumber(value)}</span>
      <span className="mt-0.5 text-xs text-muted-foreground">{note}</span>
    </button>
  );
}
