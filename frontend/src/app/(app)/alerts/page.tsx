"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, PageHeader, Section } from "@/components/common";
import { mutedAfter, type AlertPreferences } from "@/lib/alerts";
import { api, errorText } from "@/lib/api";

export default function AlertsPage() {
  const client = useQueryClient();
  const query = useQuery({ queryKey: ["alert-preferences"], queryFn: () => api<AlertPreferences>("/alerts/preferences") });
  const save = useMutation({
    mutationFn: (muted: Record<string, string[]>) => api<AlertPreferences>("/alerts/preferences", { method: "PUT", body: { muted } }),
    scope: { id: "alert-preferences" }, // one after the other, so the last click wins
    onMutate: (muted) => {
      client.setQueryData<AlertPreferences>(["alert-preferences"], (old) => old && { ...old, kinds: old.kinds.map((k) => ({ ...k, muted: Object.keys(muted).filter((c) => muted[c].includes(k.kind)) })) });
    },
    onSuccess: () => toast.success("Saved."),
    onError: (e) => {
      toast.error(errorText(e));
      client.invalidateQueries({ queryKey: ["alert-preferences"] });
    },
  });
  if (query.isPending) return <Loading />;
  if (query.isError) return <ErrorState error={query.error} retry={query.refetch} />;
  const { channels, address, reachable, kinds } = query.data;
  const outside = reachable ? Object.entries(channels) : [];
  return (
    <div className="max-w-3xl">
      <PageHeader title="My alerts" description="Every alert is shown in the app, under the bell at the top." />
      <div className="mb-4 space-y-1 text-muted-foreground empty:hidden">
        {Object.keys(channels).length === 0 && <p className="text-amber-800">Alerts by email are not set up yet. An admin can see how under Settings, Alerts.</p>}
        {Object.keys(channels).length > 0 && !reachable && <p className="text-amber-800">{address} is a demo address, so no email is sent to it.</p>}
        {outside.length > 0 && <p>Choose which ones are also sent to {address}. Alerts that come close together arrive in one email.</p>}
      </div>
      {kinds.length === 0 ? (
        <Empty>Your role gets no alerts. They go to people who prepare or approve bids.</Empty>
      ) : (
        <Section title="What you are told about">
        <ul className="divide-y">
          {kinds.map((k) => (
            <li key={k.kind} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-5 py-3.5">
              <span className="flex-1 basis-56">{k.label}</span>
              {outside.map(([channel, name]) => (
                <label key={channel} className="flex items-center gap-2">
                  <input type="checkbox" aria-label={`${name}: ${k.label}`} checked={!k.muted.includes(channel)} onChange={(e) => save.mutate(mutedAfter(kinds, channel, k.kind, e.target.checked))} />
                  {name}
                </label>
              ))}
              {outside.length === 0 && <span className="text-xs text-muted-foreground">In the app</span>}
            </li>
          ))}
        </ul>
        </Section>
      )}
    </div>
  );
}
