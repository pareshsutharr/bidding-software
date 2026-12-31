"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, FactGrid, Loading, Notice, Section, Toggle, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useIntake } from "@/components/waiting";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatDollars, formatNumber } from "@/lib/format";
import type { AiMode as State } from "@/lib/types";

const KEY = ["reader"];
const STATES: Record<State["documents"][number]["status"], [Tone, string]> = { running: ["indigo", "AI is reading"], queued: ["amber", "Waiting"], failed: ["red", "Not read"] };
const documents = (n: number) => `${formatNumber(n)} ${n === 1 ? "document" : "documents"}`;

/** The switch that lets AI read documents by itself, what it may cost, and what waits. */
export function AiMode() {
  const client = useQueryClient();
  const state = useQuery({
    queryKey: KEY,
    queryFn: () => api<State>("/reader"),
    refetchInterval: (q) => (q.state.data?.documents.some((d) => d.status === "running" || (d.status === "queued" && !q.state.data?.wait)) ? 3000 : 30_000),
  });
  const show = (data: State) => {
    client.setQueryData(KEY, data);
    client.invalidateQueries({ queryKey: ["intake"] });
  };
  const save = useMutation({
    mutationFn: (body: Pick<State, "on" | "per_day" | "usd_per_month">) => api<State>("/reader", { method: "PUT", body }),
    onSuccess: (data, sent) => {
      toast.success(sent.on === state.data?.on ? "Limits saved." : data.on ? "AI mode is on. You do not have to press anything else." : "AI mode is off.");
      show(data);
    },
    onError: (e) => toast.error(errorText(e)),
  });
  const again = useMutation({ mutationFn: () => api<State>("/reader/try", { method: "POST" }), onSuccess: show, onError: (e) => toast.error(errorText(e)) });
  if (state.isPending) return <Loading rows={5} />;
  if (state.isError) return <ErrorState error={state.error} retry={state.refetch} />;
  const { on, per_day, usd_per_month, ready, is_mock, model, today, month, month_usd, would_read, wait, documents: list } = state.data;
  const waiting = list.filter((d) => d.status !== "failed").length;
  return (
    <div className="max-w-3xl space-y-6">
      <Section title="AI reads documents by itself" label="AI mode" action={<Toggle on={on} disabled={save.isPending || (!ready && !on)} aria-label="AI mode" title={on ? "Turn off" : "Turn on"} onClick={() => save.mutate({ on: !on, per_day, usd_per_month })} />}>
        <div className="space-y-4 p-5">
          {!ready && <Notice>AI has no key yet. Put ANTHROPIC_API_KEY in the .env file and start the app again. Then you can turn this on.</Notice>}
          {is_mock && <Notice>Test reader is on. It is invented and does not use Claude.</Notice>}
          <p>{on ? <><strong className="font-semibold">AI mode is on.</strong> AI reads these by itself:</> : <><strong className="font-semibold">AI mode is off.</strong> AI reads a PDF only when someone presses “Read with AI”. Turned on, it reads these by itself:</>}</p>
          <ul className="list-disc space-y-1 pl-5">
            <li>the PDFs of every bid you accept, for special conditions and papers that are easy to miss</li>
            <li>files that the app cannot read itself, such as a buyer’s own file or a scan</li>
          </ul>
          <p className="text-muted-foreground">All other bid PDFs are read by the app itself, at no cost. AI never accepts a bid, sets a price or submits anything.{!on && would_read > 0 && ` If you turn it on now, it starts with ${documents(would_read)}.`}</p>
          <form
            key={`${per_day} ${usd_per_month}`}
            className="flex flex-wrap items-end gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              save.mutate({ on, per_day: Number(form.get("per_day")), usd_per_month: String(form.get("usd_per_month")) });
            }}
          >
            <div className="space-y-1"><Label htmlFor="per_day">Most readings in a day</Label><Input id="per_day" name="per_day" type="number" min={1} max={1000} step={1} required defaultValue={per_day} className="w-44" /></div>
            <div className="space-y-1"><Label htmlFor="usd_per_month">Most in a month (US$)</Label><Input id="usd_per_month" name="usd_per_month" type="number" min={0} max={1000} step="0.01" required defaultValue={usd_per_month} className="w-44" /></div>
            <Button type="submit" variant="outline" disabled={save.isPending}>Save limits</Button>
          </form>
        </div>
        <FactGrid inside className="border-t sm:grid-cols-3" facts={[["Read today", `${formatNumber(today)} of ${formatNumber(per_day)}`], ["Read this month", `${formatNumber(month)}, about ${formatDollars(month_usd)}`], ["Model", is_mock ? "None (test reader)" : model ?? "None"]]} />
        <ul className="list-disc space-y-1 border-t p-5 pl-10 text-xs text-muted-foreground">
          <li>A short bid PDF costs about $0.20, a long one more. The cost is worked out from the text used. Your Anthropic bill is the exact figure.</li>
          <li>Only the bid PDF is sent to Claude (Anthropic), which keeps it for 30 days. Your company papers are never sent.</li>
        </ul>
      </Section>
      <Section title="Documents for AI" count={waiting} description="Whatever waits here starts by itself">
        {wait && (
          <div className="flex flex-wrap items-center gap-3 border-b px-5 py-3.5">
            <p role="status" className="flex-1 basis-72"><span className="text-amber-800">{wait.why}</span> {wait.then}</p>
            {wait.cause === "claude" && <Button variant="outline" disabled={again.isPending} onClick={() => again.mutate()}>Try now</Button>}
          </div>
        )}
        {list.length === 0 ? <Empty inside>Nothing is waiting.</Empty> : (
          <ul className="divide-y" aria-label="Documents for AI">
            {list.map((d) => {
              const [tone, label] = STATES[d.status];
              return (
                <li key={d.id} className="space-y-1 px-5 py-3.5">
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                    <span className="min-w-0 flex-1 basis-60"><Link className="font-medium text-primary hover:underline" href={`/bids/${d.bid_id}`}>{d.bid_number}</Link><span className="block truncate text-xs text-muted-foreground">{d.filename} · since {formatDateTime(d.asked_at)}</span></span>
                    <Chip dot tone={tone}>{label}</Chip>
                  </div>
                  {d.why && <p className={d.status === "failed" ? "text-red-800" : "text-amber-800"}>{d.why}</p>}
                </li>
              );
            })}
          </ul>
        )}
      </Section>
    </div>
  );
}

/** On the Settings page: whether it is on. */
export function AiModeState() {
  const { data } = useIntake();
  if (!data) return null;
  return <span className="mt-1.5 flex flex-wrap gap-1.5"><Chip dot tone={data.ai_mode ? "green" : "slate"}>{data.ai_mode ? "On" : "Off"}</Chip>{data.wait && data.waiting > 0 && <Chip dot tone="amber">{formatNumber(data.waiting)} waiting</Chip>}</span>;
}
