"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MoreHorizontal, Plus } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Fold, Known, Loading, Notice, Section, selectClass, type Tone } from "@/components/common";
import { Field, read, readText } from "@/components/field";
import { useOpenFile } from "@/components/files";
import { useCan } from "@/components/me";
import { readSpecs, SpecList, SpecsField } from "@/components/specs";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { BidLine, BidLines, CatalogueItem, CataloguePage, Compared, Comparison, MatchResult, ScannedFile, Suggestion } from "@/lib/types";
import { useScanned } from "./reader";

const RESULTS: Record<MatchResult, [string, Tone]> = { meets: ["Meets", "green"], exceeds: ["Better than asked", "green"], deviates: ["Different", "red"], unknown: ["Not known", "amber"] };
const PICKED: Record<MatchResult, string> = { meets: "border-green-200 bg-green-50 text-green-800", exceeds: "border-green-200 bg-green-50 text-green-800", deviates: "border-red-200 bg-red-50 text-red-800", unknown: "border-amber-200 bg-amber-50 text-amber-800" };
const Tag = ({ of: [text, tone] }: { of: [string, Tone] }) => <Chip dot tone={tone}>{text}</Chip>;
const about = (i: CatalogueItem) => [`Code ${i.code}`, i.brand, i.model, i.gem_id && `GeM ID ${i.gem_id}`].filter(Boolean).join(" · ");

/** What the buyer wants, and which product of ours we offer for each item. */
export function Products({ id }: { id: string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const [editing, setEditing] = useState<BidLine | "new" | null>(null);
  const [matching, setMatching] = useState<BidLine | null>(null);
  const [adding, setAdding] = useState<ScannedFile | null>(null);
  const scanned = useScanned(id).data ?? [];
  const lines = useQuery({ queryKey: ["lines", id], queryFn: () => api<BidLines>(`/bids/${id}/lines`) });
  const act = useMutation({
    mutationFn: ({ path, method = "POST", body }: { path: string; method?: string; body?: unknown }) => api<BidLines>(path, { method, body }),
    onSuccess: () => client.invalidateQueries(),
    onError: (e) => toast.error(errorText(e)),
  });
  if (lines.isPending) return <Loading />;
  if (lines.isError) return <ErrorState error={lines.error} retry={lines.refetch} />;
  const d = lines.data;
  const work = can && d.editable;
  const start = (from: string) => act.mutate({ path: `/bids/${id}/lines/start`, body: { from } });
  const waiting = d.lines.filter((l) => l.state !== "confirmed");
  const chosen = d.lines.filter((l) => l.state === "confirmed");
  const tools = {
    work,
    busy: act.isPending,
    onChoose: setMatching,
    onEdit: setEditing,
    onRemove: (l: BidLine) => window.confirm(`Remove "${l.title}" from this bid?`) && act.mutate({ path: `/lines/${l.id}`, method: "DELETE" }),
  };
  const add = work && <Button size="sm" variant="outline" onClick={() => setEditing("new")}><Plus aria-hidden />Add an item</Button>;
  return (
    <div id="part-products" className="scroll-mt-20 space-y-5">
      {d.warnings.length > 0 && <Notice>{d.warnings.map((w) => <p key={w}>{w}</p>)}</Notice>}
      {waiting.length > 0 && d.unread_pdf && <Notice><p>These items came from GeM with Fetch bids. The specifications are only in the bid PDF. <a href={d.unread_pdf} target="_blank" rel="noreferrer" className="font-medium underline">Open the bid PDF on GeM</a> and check them, or add it on the Check step and the app lists them here.</p></Notice>}
      {work && waiting.length > 0 && scanned.filter((f) => f.specs.some((s) => !waiting.some((l) => has(l, s.name)))).map((f) => (
        <Notice key={f.file_id}><div className="flex flex-wrap items-center justify-between gap-3"><p className="min-w-0 flex-1 basis-72 break-words">OCR found {f.specs.length} {f.specs.length === 1 ? "line that looks like a specification" : "lines that look like specifications"} in the scan {f.filename}.</p><Button size="sm" onClick={() => setAdding(f)}>Check and add them</Button></div></Notice>
      ))}
      {d.lines.length === 0 && (
        <Section title="What the buyer wants" label="Items">
          <Empty inside>{d.editable ? "The app does not know the items yet. Add the bid PDF, and it lists them by itself." : "The items are listed here after you accept this bid."}</Empty>
          {work && (
            <div className="flex flex-wrap justify-center gap-2 border-t p-5">
              {d.listed > 0 && <Button disabled={act.isPending} onClick={() => start("list")}>Use the {d.listed} {d.listed === 1 ? "item" : "items"} from {d.listed_in === "pdf" ? "the PDF" : "GeM"}</Button>}
              <Button variant={d.listed ? "outline" : "default"} disabled={act.isPending} onClick={() => start("tender")}>Use the title of the bid</Button>
              <Button variant="outline" onClick={() => setEditing("new")}>Type an item</Button>
            </div>
          )}
        </Section>
      )}
      {waiting.length > 0 && <AsAsked key={waiting.map((l) => l.id).join()} id={id} lines={waiting} tools={tools} unread={!!d.unread_pdf} action={add} />}
      {chosen.length > 0 && (
        <Fold open={waiting.length > 0 ? true : undefined} title={waiting.length ? "Chosen" : "Our products"} note={waiting.length ? undefined : chosen.length === 1 ? "1 product chosen. Open this to see or change it." : `${chosen.length} products chosen. Open this to see or change them.`}>
          <ol className="divide-y">{chosen.map((l) => <Chosen key={l.id} line={l} tools={tools} />)}</ol>
          {!waiting.length && add && <div className="border-t px-5 py-3.5">{add}</div>}
        </Fold>
      )}
      {editing && <LineDialog bid={id} line={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {matching && <MatchDialog line={matching} onClose={() => setMatching(null)} />}
      {adding && <ScannedSpecs bid={id} file={adding} lines={waiting} onClose={() => setAdding(null)} />}
    </div>
  );
}

const has = (line: BidLine, name: string) => line.specs.some((s) => s.name.trim().toLowerCase() === name.trim().toLowerCase());

/** Specifications from a scan. The person corrects the text, deletes what is wrong, and only then it goes on the item. */
function ScannedSpecs({ bid, file, lines, onClose }: { bid: string; file: ScannedFile; lines: BidLine[]; onClose: () => void }) {
  const client = useQueryClient();
  const open = useOpenFile();
  const [chosen, setChosen] = useState(lines[0].id);
  const line = lines.find((l) => l.id === chosen) ?? lines[0];
  const pages = [...new Set(file.specs.map((s) => s.page))];
  const save = useMutation({
    mutationFn: async (form: FormData) => {
      const read = readSpecs(String(form.get("specs")));
      const names = new Set(read.map((s) => s.name.toLowerCase()));
      return api(`/lines/${line.id}`, { method: "PUT", body: { title: line.title, description: line.description, quantity: line.quantity, unit: line.unit, specs: [...line.specs.filter((s) => !names.has(s.name.toLowerCase())), ...read] } });
    },
    onSuccess: () => { client.invalidateQueries(); toast.success("Specifications added."); onClose(); },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader>
            <DialogTitle>Specifications from the scan</DialogTitle>
            <DialogDescription>Read by OCR, please check every line against the scan. Correct what is wrong and delete what is not a specification.</DialogDescription>
          </DialogHeader>
          <p className="flex flex-wrap gap-x-3">{pages.map((p) => <button key={p} type="button" className="text-primary underline" onClick={() => open.mutate({ path: `/bids/${bid}/documents/${file.file_id}/link`, page: p })}>Open page {p}</button>)}</p>
          {lines.length > 1 && (
            <div className="space-y-1">
              <Label htmlFor="scan-item">For which item</Label>
              <select id="scan-item" className={`${selectClass} w-full`} value={chosen} onChange={(e) => setChosen(Number(e.target.value))}>{lines.map((l, n) => <option key={l.id} value={l.id}>{n + 1}. {l.title}</option>)}</select>
            </div>
          )}
          <SpecsField specs={file.specs} hint="One on each line, written as Name: value." />
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" disabled={save.isPending}>These are right, add them</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

type Tools = { work: boolean; busy: boolean; onChoose: (l: BidLine) => void; onEdit: (l: BidLine) => void; onRemove: (l: BidLine) => void };

function LineMenu({ line: l, tools }: { line: BidLine; tools: Tools }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button type="button" size="icon-sm" variant="ghost" aria-label={`More for ${l.title}`} />}><MoreHorizontal aria-hidden /></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-52">
        <DropdownMenuItem onClick={() => tools.onEdit(l)}>Edit this item</DropdownMenuItem>
        <DropdownMenuItem disabled={tools.busy} onClick={() => tools.onRemove(l)}>Remove this item</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Most bids ask for something we make to order. One press says so for every open item; any item can still get its own product. */
function AsAsked({ id, lines, tools, unread, action }: { id: string; lines: BidLine[]; tools: Tools; unread: boolean; action: React.ReactNode }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) => api<BidLines>(`/bids/${id}/lines/as-asked`, { method: "POST", body: { lines: lines.map((l) => ({ line_id: l.id, quantity: read(form, `quantity-${l.id}`), gst_percent: read(form, "gst_percent") })) } }),
    onSuccess: () => { client.invalidateQueries(); toast.success(lines.length === 1 ? "The product is settled." : `${lines.length} products are settled.`); },
  });
  return (
    <Section title="Do we supply these exactly as the buyer asks?" label="Items" description="Check the quantities. If we offer something different for an item, choose our product for it first." action={action}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
        <ol className="divide-y">
          {lines.map((l, n) => (
            <li key={l.id} className="grid gap-x-5 gap-y-3 px-5 py-4 md:grid-cols-[minmax(0,1fr)_8rem_auto] md:items-start">
              <div className="min-w-0">
                <p className="font-medium break-words">{n + 1}. {l.title}</p>
                {l.state === "changed" && <p className="text-xs font-medium text-amber-800">The product was changed. Confirm it again.</p>}
                {l.description && l.description !== l.title && <p className="text-xs break-words text-muted-foreground">{l.description}</p>}
                {l.specs.length > 0 && <details className="mt-1 text-xs"><summary className="cursor-pointer font-medium text-primary">{l.specs.length} {l.specs.length === 1 ? "specification" : "specifications"} of the buyer</summary><div className="mt-1.5"><SpecList specs={l.specs} /></div></details>}
              </div>
              <div className="space-y-1">
                <Label htmlFor={`quantity-${l.id}`} className="text-xs text-muted-foreground">Quantity{l.unit && ` (${l.unit})`}</Label>
                <Input id={`quantity-${l.id}`} name={`quantity-${l.id}`} className="text-right tabular-nums" inputMode="decimal" required disabled={!tools.work} defaultValue={l.quantity ? formatNumber(l.quantity) : ""} />
              </div>
              {tools.work && <div className="flex items-center gap-1 md:pt-5.5"><Button type="button" variant="outline" aria-label={`Choose product for ${l.title}`} onClick={() => tools.onChoose(l)}>Choose our product</Button><LineMenu line={l} tools={tools} /></div>}
            </li>
          ))}
        </ol>
        {tools.work && (
          <div className="space-y-3 border-t bg-muted/40 px-5 py-4">
            {save.isError && <ErrorState error={save.error} />}
            <div className="flex flex-wrap items-end gap-4">
              <div className="w-28 space-y-1"><Label htmlFor="gst_percent" className="text-xs text-muted-foreground">GST % (optional)</Label><Input id="gst_percent" name="gst_percent" inputMode="decimal" placeholder="18" autoComplete="off" /></div>
              <Button type="submit" size="lg" className="max-sm:w-full" disabled={save.isPending}>{save.isPending ? "One moment…" : lines.length === 1 ? "Yes, exactly as asked" : `Yes, all ${lines.length} exactly as asked`}</Button>
            </div>
            <p className="text-xs text-muted-foreground">{unread ? "With this you say that our product meets everything the buyer asks for in the bid PDF." : "With this you say that our product meets every specification above."} Each item is added to your products, so it is suggested the next time.</p>
          </div>
        )}
      </form>
    </Section>
  );
}

function Chosen({ line: l, tools }: { line: BidLine; tools: Tools }) {
  const differs = l.comparison?.filter((r) => r.result === "deviates" || r.result === "unknown") ?? [];
  return (
    <li className="space-y-2 px-5 py-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1 basis-72">
          <p className="font-medium break-words">{l.title}</p>
          <p className="text-xs text-muted-foreground">Quantity: <Known value={formatNumber(l.quantity)} /> {l.unit}{{ pdf: " · read from the PDF", apify: " · from GeM, by Fetch bids" }[l.source]}</p>
        </div>
        {tools.work && <div className="flex items-center gap-1"><Button size="sm" variant="outline" aria-label={`Change product for ${l.title}`} onClick={() => tools.onChoose(l)}>Change product</Button><LineMenu line={l} tools={tools} /></div>}
      </div>
      {l.item && (
        <>
          <p>We offer <b>{l.item.name}</b> <span className="text-xs text-muted-foreground">{about(l.item)}{l.gst_percent && ` · GST ${formatNumber(l.gst_percent)}%`} · confirmed by {l.confirmed_by}, {formatDateTime(l.confirmed_at)}</span></p>
          {differs.length > 0 && <Notice>Different from what the buyer asks, or not known: {differs.map((r) => r.name).join(", ")}{l.note && <span className="block">Note: {l.note}</span>}</Notice>}
          {l.comparison && l.comparison.length > 0 ? <details><summary className="cursor-pointer text-xs font-medium text-primary">Compare with what the buyer asks ({l.comparison.length})</summary><div className="mt-2"><Rows rows={l.comparison} /></div></details> : <p className="text-xs text-muted-foreground">The buyer&apos;s specifications were not entered, so nothing was compared.</p>}
          {l.note && differs.length === 0 && <p>Note: {l.note}</p>}
        </>
      )}
    </li>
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
  if (found.data.in_catalogue === 0) return <p>You have no products yet. <Link href="/catalogue" className="text-primary underline">Add your products first</Link>.</p>;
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
