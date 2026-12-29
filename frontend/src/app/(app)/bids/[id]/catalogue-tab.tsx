"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Known, Loading, selectClass, type Tone } from "@/components/common";
import { Field, read, readText } from "@/components/field";
import { useCan } from "@/components/shell";
import { readSpecs, SpecList, SpecsField } from "@/components/specs";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { BidLine, BidLines, CatalogueItem, CataloguePage, Compared, Comparison, MatchResult, Suggestion } from "@/lib/types";

const RESULTS: Record<MatchResult, [string, Tone]> = { meets: ["Meets", "green"], exceeds: ["Better than asked", "green"], deviates: ["Different", "red"], unknown: ["Not known", "amber"] };
const PICKED: Record<MatchResult, string> = { meets: "border-green-200 bg-green-50 text-green-800", exceeds: "border-green-200 bg-green-50 text-green-800", deviates: "border-red-200 bg-red-50 text-red-800", unknown: "border-amber-200 bg-amber-50 text-amber-800" };
const STATES: Record<BidLine["state"], [string, Tone]> = { open: ["Product not confirmed", "amber"], changed: ["Product changed: confirm again", "amber"], confirmed: ["Confirmed", "green"] };
const Tag = ({ of: [text, tone] }: { of: [string, Tone] }) => <Chip dot tone={tone}>{text}</Chip>;
const about = (i: CatalogueItem) => [`Code ${i.code}`, i.brand, i.model, i.gem_id && `GeM ID ${i.gem_id}`].filter(Boolean).join(" · ");

export function CatalogueTab({ id }: { id: string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const [editing, setEditing] = useState<BidLine | "new" | null>(null);
  const [matching, setMatching] = useState<BidLine | null>(null);
  const lines = useQuery({ queryKey: ["lines", id], queryFn: () => api<BidLines>(`/bids/${id}/lines`) });
  const act = useMutation({
    mutationFn: ({ path, method = "POST", body }: { path: string; method?: string; body?: unknown; done?: string }) => api<BidLines>(path, { method, body }),
    onSuccess: (_, { done }) => { client.invalidateQueries(); if (done) toast.success(done); },
    onError: (e) => toast.error(errorText(e)),
  });
  if (lines.isPending) return <Loading />;
  if (lines.isError) return <ErrorState error={lines.error} retry={lines.refetch} />;
  const d = lines.data;
  const work = can && d.editable;
  const start = (from: string) => act.mutate({ path: `/bids/${id}/lines/start`, body: { from } });
  const waiting = d.lines.filter((l) => l.state !== "confirmed").length;
  return (
    <div className="space-y-4">
      {can && !d.editable && <p className="text-muted-foreground">{d.lines.length ? "Items cannot be changed at this stage." : "Shortlist this tender first. Then you can match its items with your products."}</p>}
      {d.lines.length === 0 ? (
        d.editable && (
          <div className="space-y-3">
            <Empty>No items yet. Say what the buyer wants, then choose your product for each item.</Empty>
            {work && (
              <div className="flex flex-wrap gap-2">
                {d.pdf_items > 0 && <Button disabled={act.isPending} onClick={() => start("pdf")}>Use the {d.pdf_items} {d.pdf_items === 1 ? "item" : "items"} found in the PDF</Button>}
                <Button variant={d.pdf_items ? "outline" : "default"} disabled={act.isPending} onClick={() => start("tender")}>Use the tender&apos;s own item</Button>
                <Button variant="outline" onClick={() => setEditing("new")}>Add an item</Button>
              </div>
            )}
          </div>
        )
      ) : (
        <>
          {d.warnings.map((w) => <p key={w} role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">{w}</p>)}
          <ol className="space-y-3">
            {d.lines.map((l, n) => (
              <li key={l.id} className="panel space-y-3 p-5">
                <div className="flex flex-wrap items-start gap-3">
                  <div className="min-w-0 flex-1 basis-72">
                    <p className="font-medium break-words">{n + 1}. {l.title} <Tag of={STATES[l.state]} /></p>
                    <p className="text-xs text-muted-foreground">Quantity: <Known value={formatNumber(l.quantity)} /> {l.unit}{l.source === "pdf" && " · read from the PDF"}</p>
                    {l.description && <p className="text-xs break-words text-muted-foreground">{l.description}</p>}
                    {l.state !== "confirmed" && <SpecList specs={l.specs} />}
                  </div>
                  {work && (
                    <div className="flex flex-wrap gap-1.5">
                      <Button size="sm" variant={l.state === "confirmed" ? "outline" : "default"} aria-label={`${l.state === "confirmed" ? "Change" : "Choose"} product for ${l.title}`} onClick={() => setMatching(l)}>{l.state === "confirmed" ? "Change product" : "Choose product"}</Button>
                      <Button size="sm" variant="outline" aria-label={`Edit item ${l.title}`} onClick={() => setEditing(l)}>Edit</Button>
                      <Button size="sm" variant="ghost" className="text-red-700" aria-label={`Remove item ${l.title}`} disabled={act.isPending} onClick={() => window.confirm(`Remove "${l.title}" from this tender?`) && act.mutate({ path: `/lines/${l.id}`, method: "DELETE" })}>Remove</Button>
                    </div>
                  )}
                </div>
                {l.item && l.state !== "open" && (
                  <div className="space-y-2 border-t pt-3">
                    <p><b>{l.item.name}</b> <span className="text-xs text-muted-foreground">{about(l.item)}{l.gst_percent && ` · GST ${formatNumber(l.gst_percent)}%`} · confirmed by {l.confirmed_by}, {formatDateTime(l.confirmed_at)}</span></p>
                    {l.comparison && l.comparison.length > 0 ? <Rows rows={l.comparison} /> : <p className="text-xs text-muted-foreground">The buyer&apos;s specifications were not entered, so nothing was compared.</p>}
                    {l.note && <p>Note: {l.note}</p>}
                  </div>
                )}
              </li>
            ))}
          </ol>
          {work && (
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="outline" onClick={() => setEditing("new")}>Add an item</Button>
              <Button disabled={waiting > 0 || d.ready || act.isPending} onClick={() => act.mutate({ path: `/bids/${id}/catalogue/complete`, done: "Catalogue match is complete." })}>Catalogue match complete</Button>
              {waiting > 0 && <span className="text-muted-foreground">{waiting} {waiting === 1 ? "item needs" : "items need"} a confirmed product.</span>}
            </div>
          )}
          {d.ready && <p className="font-medium text-green-800">The catalogue match is complete. Rates can be proposed on the Rate tab.</p>}
        </>
      )}
      {editing && <LineDialog bid={id} line={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {matching && <MatchDialog line={matching} onClose={() => setMatching(null)} />}
    </div>
  );
}

function Rows({ rows, onChange }: { rows: Compared[]; onChange?: (index: number, result: MatchResult) => void }) {
  return (
    <ul className="divide-y overflow-hidden rounded-lg border">
      {rows.map((r, i) => (
        <li key={i} className="grid gap-x-3 gap-y-1 px-3 py-2.5 sm:grid-cols-[1fr_1fr_1fr_12rem]">
          <span className="font-medium break-words">{r.name}</span>
          <span className="break-words"><span className="text-xs text-muted-foreground">Asked: </span>{r.required}</span>
          <span className="break-words"><span className="text-xs text-muted-foreground">Ours: </span><Known value={r.offered} /></span>
          {onChange ? (
            <span>
              <select aria-label={`Result for ${r.name}`} className={`${selectClass} w-full ${PICKED[r.result]}`} value={r.result} onChange={(e) => onChange(i, e.target.value as MatchResult)}>
                {Object.entries(RESULTS).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}
              </select>
              <span className="text-xs text-muted-foreground">{r.why}</span>
            </span>
          ) : <span><Tag of={RESULTS[r.result]} />{r.suggested && <span className="block text-xs text-muted-foreground">Set by a person. The app said: {RESULTS[r.suggested][0].toLowerCase()}</span>}</span>}
        </li>
      ))}
    </ul>
  );
}

function LineDialog({ bid, line, onClose }: { bid: string; line: BidLine | null; onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) =>
      api(line ? `/lines/${line.id}` : `/bids/${bid}/lines`, {
        method: line ? "PUT" : "POST",
        body: { title: readText(form, "title"), description: readText(form, "description"), quantity: read(form, "quantity"), unit: readText(form, "unit"), specs: readSpecs(String(form.get("specs"))) },
      }),
    onSuccess: () => { client.invalidateQueries(); onClose(); },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader>
            <DialogTitle>{line ? "Edit item" : "Add an item"}</DialogTitle>
            {line?.state === "confirmed" && <DialogDescription>If you change this item, its product must be confirmed again.</DialogDescription>}
          </DialogHeader>
          <Field name="title" label="What the buyer wants" defaultValue={line?.title} required minLength={2} maxLength={500} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field name="quantity" label="Quantity" defaultValue={line?.quantity ? formatNumber(line.quantity) : ""} inputMode="decimal" />
            <Field name="unit" label="Unit" defaultValue={line?.unit ?? ""} maxLength={60} placeholder="Nos" />
          </div>
          <div className="space-y-1"><Label htmlFor="description">Description</Label><Textarea id="description" name="description" rows={2} maxLength={4000} defaultValue={line?.description ?? ""} /></div>
          <SpecsField specs={line?.specs ?? []} hint="What the buyer asks for. One on each line, written as Name: value. For a limit write “minimum 450 mm” or “maximum 12 kg”." />
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save item</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function MatchDialog({ line, onClose }: { line: BidLine; onClose: () => void }) {
  // A removed product cannot be compared again, so the server answers with a clear message and the person picks another.
  const [chosen, setChosen] = useState<number | null>(line.item?.id ?? null);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{line.title}</DialogTitle>
          <DialogDescription>{chosen ? "Check every point. The app never calls something a match when it is not sure." : "Choose your product for this item."}</DialogDescription>
        </DialogHeader>
        {chosen ? <Check key={chosen} line={line} item={chosen} onBack={() => setChosen(null)} onClose={onClose} /> : <Pick line={line} onPick={setChosen} />}
      </DialogContent>
    </Dialog>
  );
}

function Pick({ line, onPick }: { line: BidLine; onPick: (id: number) => void }) {
  const [q, setQ] = useState("");
  const search = useDeferredValue(q.trim());
  const best = useQuery({ queryKey: ["suggestions", line.id], queryFn: () => api<Suggestion[]>(`/lines/${line.id}/suggestions`) });
  const found = useQuery({
    queryKey: ["catalogue", search, 1],
    queryFn: () => api<CataloguePage>(`/catalogue?q=${encodeURIComponent(search)}&page_size=50`),
    placeholderData: keepPreviousData,
  });
  const list = (items: [CatalogueItem, string | null][]) => (
    <ul className="divide-y overflow-hidden rounded-lg border">
      {items.map(([i, why]) => (
        <li key={i.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
          <div className="min-w-0 flex-1 basis-60"><p className="font-medium break-words">{i.name}</p><p className="text-xs text-muted-foreground">{about(i)}{why && ` · ${why}`}</p></div>
          <Button size="sm" variant="outline" aria-label={`Compare ${i.name}`} onClick={() => onPick(i.id)}>Compare</Button>
        </li>
      ))}
    </ul>
  );
  if (best.isPending || found.isPending) return <Loading rows={3} />;
  if (best.isError) return <ErrorState error={best.error} retry={best.refetch} />;
  if (found.isError) return <ErrorState error={found.error} retry={found.refetch} />;
  if (found.data.in_catalogue === 0) return <p>Your catalogue is empty. <Link href="/catalogue" className="text-primary underline">Add your products first</Link>.</p>;
  return (
    <div className="min-w-0 space-y-3">
      <Input aria-label="Search your products" placeholder="Search all your products" value={q} onChange={(e) => setQ(e.target.value)} />
      {search ? (found.data.items.length ? list(found.data.items.map((i) => [i, null])) : <p className="text-muted-foreground">No product fits this search.</p>)
        : best.data.length ? <><p className="font-medium">Best matches</p>{list(best.data.map((s) => [s.item, s.why]))}</> : <p className="text-muted-foreground">No product looks like this item. Search for one above.</p>}
    </div>
  );
}

function Check({ line, item, onBack, onClose }: { line: BidLine; item: number; onBack: () => void; onClose: () => void }) {
  const client = useQueryClient();
  const [changed, setChanged] = useState<Record<number, MatchResult>>({});
  const seen = useQuery({ queryKey: ["compare", line.id, item], queryFn: () => api<Comparison>(`/lines/${line.id}/compare/${item}`), staleTime: 0, gcTime: 0, refetchOnWindowFocus: false });
  const save = useMutation({
    mutationFn: (form: FormData) =>
      api(`/lines/${line.id}/confirm`, {
        method: "POST",
        body: { item_id: item, fingerprint: seen.data!.fingerprint, quantity: read(form, "quantity"), gst_percent: read(form, "gst_percent"), note: readText(form, "note"), results: seen.data!.rows.map((r, i) => changed[i] ?? r.result) },
      }),
    onSuccess: () => { client.invalidateQueries(); toast.success("Product confirmed."); onClose(); },
  });
  const back = <Button type="button" variant="outline" onClick={onBack}>Other product</Button>;
  if (seen.isPending) return <Loading rows={4} />;
  if (seen.isError) return <div className="space-y-3"><ErrorState error={seen.error} />{back}</div>;
  const rows = seen.data.rows.map((r, i) => ({ ...r, result: changed[i] ?? r.result }));
  const differences = rows.filter((r) => r.result === "deviates" || r.result === "unknown");
  const gst = line.item?.id === item ? (line.gst_percent ?? seen.data.item.gst_percent) : seen.data.item.gst_percent;
  return (
    <form className="min-w-0 space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
      <p><b>{seen.data.item.name}</b> <span className="text-xs text-muted-foreground">{about(seen.data.item)}</span></p>
      {rows.length ? <Rows rows={rows} onChange={(i, result) => setChanged({ ...changed, [i]: result })} /> : <p className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">This item has no specifications, so nothing can be compared. Read the buyer&apos;s PDF yourself, or close this and add the specifications with Edit.</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field name="quantity" label="Quantity (check it against the PDF)" defaultValue={line.quantity ? formatNumber(line.quantity) : ""} required inputMode="decimal" />
        <Field name="gst_percent" label="GST %" defaultValue={gst ? formatNumber(gst) : ""} inputMode="decimal" placeholder="18" />
      </div>
      <div className="space-y-1">
        <Label htmlFor="note">{differences.length ? `Why is this acceptable? (${differences.map((r) => r.name).join(", ")})` : "Note (optional)"}</Label>
        <Textarea id="note" name="note" rows={2} maxLength={2000} required={differences.length > 0} defaultValue={line.item?.id === item ? (line.note ?? "") : ""} />
        {differences.length > 0 && <p className="text-xs text-muted-foreground">These differences stay visible to your manager.</p>}
      </div>
      {save.isError && <ErrorState error={save.error} />}
      <DialogFooter>{back}<Button type="submit" disabled={save.isPending}>Confirm this product</Button></DialogFooter>
    </form>
  );
}
