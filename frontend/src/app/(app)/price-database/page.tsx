"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RefreshCw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, Notice, PageHeader, Section } from "@/components/common";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { PriceSheet } from "@/lib/types";

const TEXTS = {
  floor: { title: "Database 1: Floor price", text: "The lowest price we want for each product. It helps to fill “Lowest” on a bid.", many: "prices", unread: "rows have a price the app could not read. Correct them in the sheet." },
  ceiling: { title: "Database 2: Ceiling price", text: "What finished GeM bids were won at. It helps to fill “Highest” on a bid.", many: "finished bids", unread: "rows were left out, because the price, the quantity and the total do not fit together." },
};

export default function PriceDatabasePage() {
  if (!useCan()("view_costs")) return <Empty href="/" action="Go to Home">Only managers can open this page.</Empty>;
  return (
    <>
      <PageHeader title="Price database" description="Your two Google Sheets. The app only reads them, once every hour. Only managers see these prices." />
      <Sheets />
    </>
  );
}

function Sheets() {
  const sheets = useQuery({ queryKey: ["price-sheets"], queryFn: () => api<PriceSheet[]>("/price-sheets") });
  if (sheets.isPending) return <Loading rows={4} />;
  if (sheets.isError) return <ErrorState error={sheets.error} retry={sheets.refetch} />;
  return <div className="max-w-3xl space-y-5">{sheets.data.map((s) => <Sheet key={s.kind} sheet={s} />)}</div>;
}

function Sheet({ sheet: s }: { sheet: PriceSheet }) {
  const client = useQueryClient();
  const [changing, setChanging] = useState(false);
  const { title, text, many, unread } = TEXTS[s.kind];
  const done = (all: PriceSheet[]) => {
    client.setQueryData(["price-sheets"], all);
    client.invalidateQueries({ queryKey: ["price-help"] });
    return all.find((x) => x.kind === s.kind)!;
  };
  const connect = useMutation({
    mutationFn: (link: string) => api<PriceSheet[]>(`/price-sheets/${s.kind}`, { method: "PUT", body: { link } }),
    onSuccess: (all) => { setChanging(false); toast.success(`Connected: ${formatNumber(done(all).prices)} ${many}.`); },
  });
  const again = useMutation({
    mutationFn: () => api<PriceSheet[]>(`/price-sheets/${s.kind}/read`, { method: "POST" }),
    onSuccess: (all) => { const now = done(all); if (!now.error) toast.success(`Up to date: ${formatNumber(now.prices)} ${many}.`); },
  });
  return (
    <Section title={title} description={text} action={<State sheet={s} />}>
      <div className="space-y-4 p-5">
        {s.link && (
          <>
            {s.error && <Notice tone="red">{s.error} The {many} from {formatDateTime(s.read_at)} are still used.</Notice>}
            <a href={s.link} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1.5 font-medium text-primary underline underline-offset-4"><span className="truncate">{s.link}</span><ExternalLink aria-hidden className="size-4 shrink-0" /></a>
            <p><b className="text-lg tabular-nums">{formatNumber(s.prices)}</b> {many}, read {formatDateTime(s.read_at)}</p>
            <ul className="flex flex-wrap gap-1.5">{s.groups.map((g) => <li key={g.name}><Chip>{g.name}: {formatNumber(g.prices)}</Chip></li>)}</ul>
            {s.unread > 0 && <p className="text-amber-800">{formatNumber(s.unread)} {unread}</p>}
          </>
        )}
        {(!s.link || changing) && (
          <form className="space-y-1.5" onSubmit={(e) => { e.preventDefault(); connect.mutate(String(new FormData(e.currentTarget).get("link"))); }}>
            <Label htmlFor={`link-${s.kind}`}>Link of the Google Sheet</Label>
            <div className="flex flex-wrap gap-2">
              <Input id={`link-${s.kind}`} name="link" type="url" required maxLength={500} placeholder="https://docs.google.com/spreadsheets/d/…" className="min-w-0 flex-1 basis-72" />
              <Button type="submit" disabled={connect.isPending}>{connect.isPending ? "Reading the sheet…" : "Connect"}</Button>
            </div>
            <p className="text-xs text-muted-foreground">In Google Sheets press Share, choose “Anyone with the link” as Viewer, then Copy link. Anyone who has the link can read the prices.</p>
          </form>
        )}
        {connect.isError && <ErrorState error={connect.error} />}
        {again.isError && <ErrorState error={again.error} />}
        {s.link && (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" disabled={again.isPending || connect.isPending} onClick={() => again.mutate()}><RefreshCw aria-hidden className={again.isPending ? "animate-spin" : undefined} />{again.isPending ? "Reading the sheet…" : "Read again now"}</Button>
            <Button variant="ghost" onClick={() => { connect.reset(); setChanging(!changing); }}>{changing ? "Keep this link" : "Change the link"}</Button>
          </div>
        )}
      </div>
    </Section>
  );
}

function State({ sheet: s }: { sheet: PriceSheet }) {
  return <Chip dot tone={!s.link ? "slate" : s.error ? "red" : "green"}>{!s.link ? "Not connected" : s.error ? "Last read failed" : "Connected"}</Chip>;
}
