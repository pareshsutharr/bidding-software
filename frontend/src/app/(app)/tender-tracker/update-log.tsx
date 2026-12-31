"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, Section, Toggle, type Tone } from "@/components/common";
import { useCan } from "@/components/me";
import { Pager } from "@/components/pager";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatDollars, formatNumber } from "@/lib/format";
import type { Page, Tracker, TrackerLimits, TrackerRun } from "@/lib/tracker";

const SIZE = 20;
const HOW: Record<TrackerRun["status"], [string, Tone]> = { running: ["Running", "indigo"], succeeded: ["Complete", "green"], partial: ["Not complete", "amber"], failed: ["Failed", "red"] };

export function UpdateLog({ settings, toCheck }: { settings: Tracker["settings"]; toCheck: number }) {
  const [page, setPage] = useState(1);
  const runs = useQuery({ queryKey: ["tracker", "runs", page], queryFn: () => api<Page<TrackerRun>>(`/tender-tracker/runs?page=${page}&page_size=${SIZE}`), placeholderData: keepPreviousData, refetchInterval: 60_000 });
  return (
    <div className="space-y-5">
      <Settings settings={settings} toCheck={toCheck} />
      {runs.isPending ? <Loading /> : runs.isError ? <ErrorState error={runs.error} retry={runs.refetch} /> : runs.data.total === 0 ? <Empty>No update has run yet.</Empty> : (
        <Section title="Updates" count={runs.data.total}>
          <ul className="divide-y">{runs.data.items.map((r) => <Run key={r.id} r={r} />)}</ul>
        </Section>
      )}
      <Pager page={page} total={runs.data?.total ?? 0} size={SIZE} onPage={setPage} />
    </div>
  );
}

function Run({ r }: { r: TrackerRun }) {
  const [label, tone] = HOW[r.status];
  return (
    <li className="space-y-1.5 px-5 py-3.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="min-w-0 flex-1 basis-56"><span className="font-medium">{formatDateTime(r.started_at)}</span><span className="block text-xs text-muted-foreground">{r.daily ? "Daily update" : `Update Status, by ${r.started_by ?? "someone"}`}</span></span>
        <span className="tabular-nums">{r.total === 0 ? "Nothing to check" : `${formatNumber(r.checked)} of ${formatNumber(r.total)} checked, ${formatNumber(r.changed)} changed`}</span>
        <span className="w-20 text-right text-xs text-muted-foreground tabular-nums">{formatDollars(r.cost_usd)}</span>
        <Chip dot tone={tone}>{label}</Chip>
      </div>
      {r.message && <p className="text-xs text-amber-800">{r.message}</p>}
      {r.problems.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-amber-800">{formatNumber(r.failed)} could not be checked</summary>
          <ul className="mt-1 space-y-1">{r.problems.map((p) => <li key={p.bid_id}><Link href={`/bids/${p.bid_id}`} className="text-primary hover:underline">{p.bid_number}</Link>: {p.error}</li>)}</ul>
          {r.failed > r.problems.length && <p className="text-muted-foreground">Showing the first {r.problems.length}.</p>}
        </details>
      )}
    </li>
  );
}

function Settings({ settings: s, toCheck }: { settings: Tracker["settings"]; toCheck: number }) {
  const client = useQueryClient();
  const admin = useCan()("manage_settings");
  const save = useMutation({
    mutationFn: (body: TrackerLimits) => api<Tracker>("/tender-tracker/settings", { method: "PUT", body }),
    onSuccess: (data) => { client.setQueryData(["tracker", "summary"], data); toast.success("Saved."); },
    onError: (e) => toast.error(errorText(e)),
  });
  const now = { daily: s.daily, daily_limit_usd: s.daily_limit_usd, monthly_limit_usd: s.monthly_limit_usd };
  return (
    <Section
      title="Daily update at 9:00"
      description={`Used today ${formatDollars(s.spent_today)} of ${formatDollars(s.daily_limit_usd)}, this month ${formatDollars(s.spent_month)} of ${formatDollars(s.monthly_limit_usd)}`}
      action={admin ? <Toggle on={s.daily} disabled={save.isPending} aria-label="Update every day" title={s.daily ? "Turn off" : "Turn on"} onClick={() => save.mutate({ ...now, daily: !s.daily })} /> : <Chip>{s.daily ? "On" : "Off"}</Chip>}
    >
      <div className="space-y-4 px-5 py-4">
        {admin && (
          <form
            key={`${s.daily_limit_usd} ${s.monthly_limit_usd}`}
            className="flex flex-wrap items-end gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              save.mutate({ ...now, daily_limit_usd: String(form.get("day")), monthly_limit_usd: String(form.get("month")) });
            }}
          >
            <div className="space-y-1"><Label htmlFor="day">Most in a day (US$)</Label><Input id="day" name="day" type="number" min={0} max={100} step="0.01" required defaultValue={s.daily_limit_usd} className="w-36" /></div>
            <div className="space-y-1"><Label htmlFor="month">Most in a month (US$)</Label><Input id="month" name="month" type="number" min={0} max={1000} step="0.01" required defaultValue={s.monthly_limit_usd} className="w-36" /></div>
            <Button type="submit" variant="outline" disabled={save.isPending}>Save limits</Button>
          </form>
        )}
        <p className="text-xs text-muted-foreground">Each bid costs about $0.006 for one check, through Apify. {formatNumber(toCheck)} {toCheck === 1 ? "bid is" : "bids are"} followed now. A bid is checked from its closing time until its order is awarded. These limits are apart from those of Fetch bids. The computer that runs the app must be on.</p>
      </div>
    </Section>
  );
}
