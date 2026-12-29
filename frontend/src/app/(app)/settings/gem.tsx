"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ErrorState, Loading, Section, Toggle } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatDollars } from "@/lib/format";
import type { ApifySettings } from "@/lib/types";

const HOW: Record<string, string> = { running: "Running", succeeded: "Complete", partial: "Not complete", failed: "Failed" };
type Limits = Pick<ApifySettings, "enabled" | "daily_limit_usd" | "monthly_limit_usd">;

/** The admin's switch and spending limits for "Fetch bids", and what it cost. */
export function GemSource() {
  const client = useQueryClient();
  const settings = useQuery({ queryKey: ["gem-settings"], queryFn: () => api<ApifySettings>("/gem/settings") });
  const save = useMutation({
    mutationFn: (body: Limits) => api<ApifySettings>("/gem/settings", { method: "PUT", body }),
    onSuccess: (data) => {
      client.setQueryData(["gem-settings"], data);
      client.invalidateQueries({ queryKey: ["gem-fetch"] });
      toast.success("Saved.");
    },
    onError: (e) => toast.error(errorText(e)),
  });
  if (settings.isPending) return <Loading rows={2} />;
  if (settings.isError) return <ErrorState error={settings.error} retry={settings.refetch} />;
  const { connected, enabled, daily_limit_usd, monthly_limit_usd, spent_today, spent_month, runs } = settings.data;
  return (
    <Section
      title="Fetch bids, through Apify"
      description={`Used today ${formatDollars(spent_today)}, this month ${formatDollars(spent_month)}`}
      action={<Toggle on={enabled} disabled={save.isPending} aria-label="Allow fetching bids" title={enabled ? "Turn off" : "Turn on"} onClick={() => save.mutate({ enabled: !enabled, daily_limit_usd, monthly_limit_usd })} />}
    >
      <div className="space-y-4 px-5 py-4">
        {!connected && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">The Apify token is missing. Put it after <code>APIFY_TOKEN=</code> in the <code>.env</code> file, then restart the app.</p>}
        {!enabled && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">Fetching bids is turned off.</p>}
        <form
          key={`${daily_limit_usd} ${monthly_limit_usd}`}
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            save.mutate({ enabled, daily_limit_usd: String(form.get("daily")), monthly_limit_usd: String(form.get("monthly")) });
          }}
        >
          <div className="space-y-1"><Label htmlFor="daily">Most in a day (US$)</Label><Input id="daily" name="daily" type="number" min={0} max={100} step="0.01" required defaultValue={daily_limit_usd} className="w-36" /></div>
          <div className="space-y-1"><Label htmlFor="monthly">Most in a month (US$)</Label><Input id="monthly" name="monthly" type="number" min={0} max={1000} step="0.01" required defaultValue={monthly_limit_usd} className="w-36" /></div>
          <Button type="submit" variant="outline" disabled={save.isPending}>Save limits</Button>
        </form>
        {runs.length > 0 && (
          <div className="space-y-1">
            <h3 className="text-xs font-medium text-muted-foreground">Last runs, one for each keyword</h3>
            <ul aria-label="Last runs" className="divide-y rounded-lg border text-sm">
              {runs.map((run) => (
                <li key={run.id} className="flex flex-wrap items-baseline gap-x-3 px-3 py-2">
                  <span className="text-muted-foreground">{formatDateTime(run.started_at)}</span>
                  <span className="flex-1 basis-40 wrap-anywhere">{HOW[run.status] ?? run.status}{run.error && `: ${run.error}`}</span>
                  <span className="tabular-nums">{run.cost_usd !== null ? formatDollars(run.cost_usd) : `up to ${formatDollars(run.max_charge_usd ?? "0")}`}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
          <li>Apify is an unofficial, paid service of somebody else. It is not a GeM API, and it can stop working when GeM changes its site.</li>
          <li>Nothing is fetched until a person presses Start fetching. A run never costs more than what is left of these limits.</li>
          <li>Apify gets your keywords, and nothing else about your company. If GeM refuses, fetching stops at once.</li>
        </ul>
      </div>
    </Section>
  );
}
