"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, MoreHorizontal } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, Notice, PageHeader } from "@/components/common";
import { DocumentDialog, ExpiryBadge, FoundDates, useLibrary } from "@/components/documents";
import { FileButton, useOpenFile } from "@/components/files";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText, upload } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { AddedDocuments, CompanyDocument } from "@/lib/types";
import { cn } from "@/lib/utils";

const SHOW: Record<string, [string, (d: CompanyDocument) => boolean]> = {
  all: ["All", () => true],
  expired: ["Expired", (d) => d.expiry === "expired"],
  soon: ["Expires this month", (d) => d.expiry === "soon"],
  unknown: ["No expiry date", (d) => d.expiry === "unknown"],
  unverified: ["Not verified", (d) => !d.verified_at],
};

export default function DocumentsPage() {
  const can = useCan();
  const client = useQueryClient();
  const library = useLibrary();
  const asked = useSearchParams().get("show") ?? "";
  const show = SHOW[asked] ? asked : "all";
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<CompanyDocument | null>(null);
  const [answering, setAnswering] = useState(false);
  const add = useMutation({
    mutationFn: (files: File[]) => upload<AddedDocuments>("/documents", files),
    onSuccess: ({ added }) => { if (added.length) toast.success(`${added.length} added. The app now looks for the expiry dates.`); },
    onSettled: () => client.invalidateQueries(),
  });
  const words = q.trim().toLowerCase();
  const all = library.data ?? [];
  const shown = all.filter((d) => SHOW[show][1](d) && `${d.title} ${d.type_label} ${d.state ?? ""}`.toLowerCase().includes(words));
  const undated = all.filter((d) => d.expiry === "unknown" && d.look && !d.look.found.length && !d.look.unclear.length && !d.look.problem);
  const offices = [...new Set(all.filter((d) => d.doc_type === "office_proof" && d.state && d.expiry !== "expired").map((d) => d.state))].sort();

  return (
    <>
      <PageHeader title="Our papers" description="Add a paper once, and the app finds it for every bid that asks for it. PDF, JPG or PNG. The app looks for the expiry date by itself. They are never sent to the AI reader.">
        {can("work_bids") && <FileButton label="Add papers" name="Choose papers" multiple variant="default" pending={add.isPending} onPick={(files) => add.mutate(files)} />}
      </PageHeader>
      {add.isError && <div className="mb-4"><ErrorState error={add.error} /></div>}
      {!!add.data?.rejected.length && (
        <div className="mb-4"><Notice tone="red">
          <p className="font-medium">These files were not added:</p>
          <ul>{add.data.rejected.map((r, i) => <li key={i}>{r.filename}: {r.error}</li>)}</ul>
        </Notice></div>
      )}
      {library.isPending ? <Loading /> : library.isError ? <ErrorState error={library.error} retry={library.refetch} /> : all.length === 0 ? (
        <Empty>No papers yet. Add your PAN, GST, turnover certificate, OEM authorisation and other papers once.</Empty>
      ) : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
            <Input className="sm:max-w-72" aria-label="Search papers" placeholder="Search by name, kind or state" value={q} onChange={(e) => setQ(e.target.value)} />
            <div role="group" aria-label="Show" className="flex flex-wrap gap-1.5">
              {Object.entries(SHOW).map(([key, [label, fits]]) => {
                const count = all.filter(fits).length;
                if (!count && key !== show) return null;
                return <button key={key} type="button" aria-pressed={show === key} onClick={() => window.history.replaceState(null, "", key === "all" ? "/documents" : `?show=${key}`)} className={cn("h-8 rounded-full border px-3 font-medium outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/50", show === key ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:bg-muted")}>{label} <span className={cn("tabular-nums", show !== key && "text-muted-foreground")}>{formatNumber(count)}</span></button>;
              })}
            </div>
          </div>
          {can("work_bids") && undated.length > 1 && (show === "all" || show === "unknown") && (
            <div className="panel flex flex-wrap items-center gap-x-5 gap-y-3 px-5 py-4">
              <p className="min-w-0 flex-1 basis-72"><b className="font-semibold">{formatNumber(undated.length)} papers have no expiry date printed in them.</b> <span className="text-muted-foreground">Most are declarations and old orders. You can answer for all of them at once.</span></p>
              <Button onClick={() => setAnswering(true)}>Answer for all</Button>
            </div>
          )}
          {shown.length === 0 ? <Empty>No paper fits this search.</Empty> : [...new Set(shown.map((d) => d.category))].sort().map((category) => {
            const papers = shown.filter((d) => d.category === category);
            return (
              <section key={category} aria-label={category} className="panel overflow-hidden">
                <h2 className="border-b bg-muted/40 px-5 py-3 font-semibold">{category} <span className="font-normal text-muted-foreground tabular-nums">({papers.length})</span></h2>
                <ul className="divide-y">{papers.map((d) => <Paper key={d.id} item={d} onEdit={() => setEditing(d)} />)}</ul>
              </section>
            );
          })}
          {offices.length > 0 && <p className="text-muted-foreground">Office proof on file for: {offices.join(", ")}</p>}
        </div>
      )}
      {editing && <DocumentDialog document={editing} onClose={() => setEditing(null)} />}
      {answering && <NoExpiryDialog papers={undated} onClose={() => setAnswering(false)} />}
    </>
  );
}

// Kinds that normally do not run out. The others may, even without a printed date: buyers want a recent test report or OEM letter.
const LASTING = new Set(["undertaking", "local_content", "emd", "past_performance", "experience", "balance_sheet", "itr", "gst_return", "gst", "incorporation"]);

/** One answer for many papers in which no date is printed. The person sees the list and can change it. */
function NoExpiryDialog({ papers, onClose }: { papers: CompanyDocument[]; onClose: () => void }) {
  const client = useQueryClient();
  const open = useOpenFile();
  const [list] = useState(() => [...papers].sort((a, b) => Number(LASTING.has(b.doc_type)) - Number(LASTING.has(a.doc_type)) || a.title.localeCompare(b.title)));
  const [chosen, setChosen] = useState(() => new Set(papers.filter((d) => LASTING.has(d.doc_type)).map((d) => d.id)));
  const save = useMutation({
    mutationFn: () => api<{ changed: number; left: number }>("/documents/no-expiry", { method: "POST", body: { documents: list.filter((d) => chosen.has(d.id)).map((d) => ({ id: d.id, version_no: d.version_no })) } }),
    onSuccess: ({ changed, left }) => {
      client.invalidateQueries();
      toast.success(`${changed} ${changed === 1 ? "paper does" : "papers do"} not expire.${left ? ` ${left} changed in the meantime and were left alone.` : ""}`);
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="flex max-h-[90dvh] flex-col sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Which of these papers do not expire?</DialogTitle>
          <DialogDescription>No expiry date is printed in them. The kinds that normally do not expire are ticked. For the others, enter a date later.</DialogDescription>
        </DialogHeader>
        <ul className="min-h-0 flex-1 divide-y overflow-y-auto rounded-lg border">
          {list.map((d) => (
            <li key={d.id} className="flex items-center gap-3 px-3 py-2.5">
              <label className="flex min-w-0 flex-1 items-start gap-3">
                <input type="checkbox" className="mt-0.5 size-4.5 shrink-0" checked={chosen.has(d.id)} onChange={(e) => { const next = new Set(chosen); if (e.target.checked) next.add(d.id); else next.delete(d.id); setChosen(next); }} />
                <span className="min-w-0"><span className="block break-words">{d.title}</span>{d.type_label !== d.title && <span className="block text-xs text-muted-foreground">{d.type_label}</span>}</span>
              </label>
              <Button size="sm" variant="ghost" aria-label={`Look at ${d.title}`} onClick={() => open.mutate({ path: `/documents/${d.id}/link` })}>Open</Button>
            </li>
          ))}
        </ul>
        {save.isError && <ErrorState error={save.error} />}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={save.isPending || chosen.size === 0} onClick={() => save.mutate()}>{chosen.size === 1 ? "This paper does" : `These ${formatNumber(chosen.size)} papers do`} not expire</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Paper({ item: d, onEdit }: { item: CompanyDocument; onEdit: () => void }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const open = useOpenFile();
  const act = useMutation({
    mutationFn: ({ path = "", method, body }: { path?: string; method: string; body?: unknown }) => api(`/documents/${d.id}${path}`, { method, body }),
    onSuccess: () => client.invalidateQueries(),
    onError: (e) => toast.error(errorText(e)),
  });
  const replace = useMutation({
    mutationFn: ([file]: File[]) => upload(`/documents/${d.id}/versions`, [file]),
    onSuccess: () => { client.invalidateQueries(); toast.success("New copy saved. The app now looks for its expiry date."); },
    onError: (e) => toast.error(errorText(e)),
  });
  const expiry = (expires_on: string | null) => act.mutate({ method: "PUT", body: { title: d.title, doc_type: d.doc_type, state: d.state, expires_on, no_expiry: !expires_on } });
  const otherDate = !!d.expires_on && !d.verified_at && !!d.look?.found.some((f) => f.on) && !d.look.found.some((f) => f.on === d.expires_on);
  const old = d.versions.filter((v) => v.version_no !== d.version_no).sort((a, b) => b.version_no - a.version_no);
  return (
    <li className="space-y-3 px-5 py-3.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5">
        <div className="min-w-0 flex-1 basis-64">
          <p className="font-medium break-words">{d.title}</p>
          <p className="text-xs text-muted-foreground">{[d.type_label !== d.title && d.type_label, d.state, d.version_no > 1 && `copy ${d.version_no}`, d.used_by > 0 && `used by ${d.used_by} ${d.used_by === 1 ? "bid" : "bids"}`].filter(Boolean).join(" · ")}</p>
        </div>
        <span className="flex flex-wrap items-center gap-1.5">
          <ExpiryBadge expiry={d.expiry} on={d.expires_on} />
          {d.verified_at ? <Chip dot tone="green" title={`${d.verified_by ?? ""} ${formatDateTime(d.verified_at)}`}>Verified</Chip>
            : (!can || d.expiry === "unknown") && <Chip dot tone="amber">Not verified</Chip>}
        </span>
        <span className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" aria-label={`Open ${d.title}`} onClick={() => open.mutate({ path: `/documents/${d.id}/link` })}>Open</Button>
          {can && !d.verified_at && d.expiry !== "unknown" && <Button size="sm" variant="outline" aria-label={`Verify ${d.title}`} title="You looked at the paper, and what is written here is right" disabled={act.isPending} onClick={() => act.mutate({ path: "/verify", method: "POST", body: { verified: true, version_no: d.version_no } })}><BadgeCheck aria-hidden />Verify</Button>}
          {can && (
            <>
              <FileButton variant={d.expiry === "expired" ? "default" : "outline"} label="New copy" name={`New copy of ${d.title}`} pending={replace.isPending} onPick={(files) => replace.mutate(files)} />
              <DropdownMenu>
                <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label={`More for ${d.title}`} />}><MoreHorizontal aria-hidden /></DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="min-w-52">
                  <DropdownMenuItem onClick={onEdit}>Edit details</DropdownMenuItem>
                  {old.map((v) => <DropdownMenuItem key={v.version_no} onClick={() => open.mutate({ path: `/documents/${d.id}/link?version=${v.version_no}` })}>Open old copy {v.version_no}</DropdownMenuItem>)}
                  <DropdownMenuItem disabled={act.isPending} onClick={() => window.confirm(`Remove "${d.title}"?${d.used_by ? ` ${d.used_by} ${d.used_by === 1 ? "bid uses" : "bids use"} it and will need another paper.` : ""}`) && act.mutate({ method: "DELETE" })}>Remove</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          )}
        </span>
      </div>
      {can && otherDate && (
        <div className="space-y-2 rounded-lg bg-amber-50 px-3 py-2.5">
          <p className="text-xs font-medium text-amber-900">A different date is printed in this paper. Please check it before you verify.</p>
          <FoundDates document={d} busy={act.isPending} onUse={expiry} />
        </div>
      )}
      {can && d.expiry === "unknown" && (
        <div className="space-y-2.5 rounded-lg bg-muted/50 px-3 py-2.5">
          <FoundDates document={d} busy={act.isPending} onUse={expiry} />
          <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); expiry(String(new FormData(e.currentTarget).get("until"))); }}>
            <Label htmlFor={`until-${d.id}`} className="font-normal">Valid until</Label>
            <Input id={`until-${d.id}`} name="until" type="date" required className="w-40" />
            <Button type="submit" size="sm" variant="outline" disabled={act.isPending}>Save</Button>
            <span className="text-muted-foreground">or</span>
            <Button type="button" size="sm" variant="outline" aria-label={`${d.title} does not expire`} disabled={act.isPending} onClick={() => expiry(null)}>It does not expire</Button>
          </form>
        </div>
      )}
    </li>
  );
}
