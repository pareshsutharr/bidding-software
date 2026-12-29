"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, ExternalLink, FileText, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, PageHeader, selectClass } from "@/components/common";
import { DocumentDialog, ExpiryBadge, useLibrary } from "@/components/documents";
import { FileButton, useOpenFile } from "@/components/files";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, errorText, upload } from "@/lib/api";
import { formatDateTime, formatSize } from "@/lib/format";
import type { AddedDocuments, CompanyDocument } from "@/lib/types";

const SHOW: Record<string, [string, (d: CompanyDocument) => boolean]> = {
  all: ["All documents", () => true],
  attention: ["Needs attention", (d) => !d.verified_at || d.expiry === "expired" || d.expiry === "soon" || d.expiry === "unknown"],
  expired: ["Expired", (d) => d.expiry === "expired"],
  soon: ["Expires within 30 days", (d) => d.expiry === "soon"],
  unverified: ["Not verified", (d) => !d.verified_at],
};

export default function DocumentsPage() {
  const can = useCan();
  const client = useQueryClient();
  const library = useLibrary();
  const [q, setQ] = useState("");
  const [show, setShow] = useState("all");
  const [editing, setEditing] = useState<CompanyDocument | null>(null);
  const add = useMutation({
    mutationFn: (files: File[]) => upload<AddedDocuments>("/documents", files),
    onSuccess: ({ added }) => { if (added.length) toast.success(`${added.length} added. Now enter each expiry date and verify it.`); },
    onSettled: () => client.invalidateQueries(),
  });
  const words = q.trim().toLowerCase();
  const shown = library.data?.filter((d) => SHOW[show][1](d) && `${d.title} ${d.type_label} ${d.state ?? ""}`.toLowerCase().includes(words)) ?? [];
  const offices = [...new Set(library.data?.filter((d) => d.doc_type === "office_proof" && d.state && d.expiry !== "expired").map((d) => d.state))].sort();

  return (
    <>
      <PageHeader title="Documents" description="Your company's papers, used again for every tender. PDF, JPG or PNG. They stay in this app and are never sent to the AI reader.">
        {can("work_bids") && <FileButton label="Add documents" name="Choose documents" multiple variant="default" pending={add.isPending} onPick={(files) => add.mutate(files)} />}
      </PageHeader>
      {add.isError && <div className="mb-3"><ErrorState error={add.error} /></div>}
      {!!add.data?.rejected.length && (
        <div role="alert" className="mb-3 rounded-xl border border-red-200 bg-red-50 p-3 text-red-900">
          <p className="font-medium">These files were not added:</p>
          <ul>{add.data.rejected.map((r, i) => <li key={i}>{r.filename}: {r.error}</li>)}</ul>
        </div>
      )}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Input className="sm:max-w-72" aria-label="Search documents" placeholder="Search by name, kind or state" value={q} onChange={(e) => setQ(e.target.value)} />
        <select aria-label="Show" className={selectClass} value={show} onChange={(e) => setShow(e.target.value)}>
          {Object.entries(SHOW).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}
        </select>
        {library.isSuccess && <span className="text-muted-foreground">Office proof on file for: {offices.join(", ") || "no state yet"}</span>}
      </div>
      {library.isPending ? <Loading /> : library.isError ? <ErrorState error={library.error} retry={library.refetch} /> : library.data.length === 0 ? (
        <Empty>No documents yet. Add your PAN, GST, turnover certificate, OEM authorisation and other papers once.</Empty>
      ) : shown.length === 0 ? <Empty>No document fits this search.</Empty> : (
        <div className="space-y-6">
          {[...new Set(shown.map((d) => d.category))].sort().map((category) => {
            const papers = shown.filter((d) => d.category === category);
            return (
              <section key={category} aria-label={category}>
                <h2 className="mb-2.5 font-semibold">{category} <span className="font-normal text-muted-foreground tabular-nums">({papers.length})</span></h2>
                <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">{papers.map((d) => <DocumentCard key={d.id} item={d} onEdit={() => setEditing(d)} />)}</ul>
              </section>
            );
          })}
        </div>
      )}
      {editing && <DocumentDialog document={editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function DocumentCard({ item: d, onEdit }: { item: CompanyDocument; onEdit: () => void }) {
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
    onSuccess: () => { client.invalidateQueries(); toast.success("New version saved. Enter its expiry date and verify it."); },
    onError: (e) => toast.error(errorText(e)),
  });
  const latest = d.versions.find((v) => v.version_no === d.version_no);
  const old = d.versions.filter((v) => v.version_no !== d.version_no).sort((a, b) => b.version_no - a.version_no);
  return (
    <li className="panel flex min-w-0 flex-col gap-3 p-4">
      <div className="flex items-start justify-between gap-3">
        <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><FileText className="size-4.5" /></span>
        <Chip dot tone={d.verified_at ? "green" : "amber"} title={d.verified_at ? `${d.verified_by ?? ""} ${formatDateTime(d.verified_at)}` : undefined}>{d.verified_at ? "Verified" : "Not verified"}</Chip>
      </div>
      <div className="min-w-0">
        <p className="font-medium break-words">{d.title}</p>
        <p className="text-xs text-muted-foreground">{d.type_label}{d.state && ` · ${d.state}`}</p>
      </div>
      <ExpiryBadge expiry={d.expiry} on={d.expires_on} />
      <p className="text-xs text-muted-foreground">
        Version {d.version_no}{latest && ` · ${latest.pages} ${latest.pages === 1 ? "page" : "pages"} · ${formatSize(latest.size_bytes)}`}
        {latest && <><br />{formatDateTime(latest.created_at)}</>}
        <br />Used by {d.used_by} {d.used_by === 1 ? "tender" : "tenders"}
      </p>
      {old.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer">Older versions</summary>
          <ul>{old.map((v) => <li key={v.version_no}><button type="button" className="text-primary underline" onClick={() => open.mutate({ path: `/documents/${d.id}/link?version=${v.version_no}` })}>Version {v.version_no}: {v.filename}</button></li>)}</ul>
        </details>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-1 border-t pt-3">
        <Button size="sm" variant="outline" aria-label={`Open ${d.title}`} onClick={() => open.mutate({ path: `/documents/${d.id}/link` })}><ExternalLink aria-hidden />Open</Button>
        {can && !d.verified_at && <Button size="sm" variant="outline" aria-label={`Verify ${d.title}`} disabled={act.isPending} onClick={() => (d.expiry === "unknown" ? (toast.info("First enter the expiry date, or choose 'Does not expire'."), onEdit()) : act.mutate({ path: "/verify", method: "POST", body: { verified: true, version_no: d.version_no } }))}><BadgeCheck aria-hidden />Verify</Button>}
        {can && (
          <span className="ml-auto flex">
            <Button size="icon-sm" variant="ghost" title="Edit" aria-label={`Edit ${d.title}`} onClick={onEdit}><Pencil aria-hidden /></Button>
            <FileButton iconOnly variant="ghost" label="New version" name={`New version of ${d.title}`} pending={replace.isPending} onPick={(files) => replace.mutate(files)} />
            <Button size="icon-sm" variant="ghost" className="text-red-700" title="Remove" aria-label={`Remove ${d.title}`} disabled={act.isPending} onClick={() => window.confirm(`Remove "${d.title}"?${d.used_by ? ` ${d.used_by} tender(s) use it and will need another document.` : ""}`) && act.mutate({ method: "DELETE" })}><Trash2 aria-hidden /></Button>
          </span>
        )}
      </div>
    </li>
  );
}
