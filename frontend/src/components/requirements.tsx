"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, Loading, type Tone } from "@/components/common";
import { DocumentDialog, ExpiryBadge, TypeSelect, useLibrary } from "@/components/documents";
import { FileButton, useOpenFile } from "@/components/files";
import { ReasonDialog } from "@/components/reason-dialog";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText, upload } from "@/lib/api";
import type { CompanyDocument, Paper, Requirement, RequirementStatus } from "@/lib/types";

export const STATUS_TEXT: Record<RequirementStatus, string> = { available: "Available", confirm: "Check and confirm", expired: "Expired", missing: "Missing", not_needed: "Not needed" };
const TONE: Record<RequirementStatus, Tone> = { available: "green", confirm: "amber", expired: "red", missing: "red", not_needed: "slate" };
export const RequirementBadge = ({ status }: { status: RequirementStatus }) => <Chip dot tone={TONE[status]}>{STATUS_TEXT[status]}</Chip>;

/** Every change here can alter lists, counts, packages and the bid's next step, so all of them are loaded again. */
function useChange() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ path, method, body }: { path: string; method: string; body?: unknown }) => api(path, { method, body }),
    onSuccess: () => client.invalidateQueries(),
  });
}

function PaperLine({ paper }: { paper: Paper }) {
  const open = useOpenFile();
  const can = useCan()("work_bids");
  const [editing, setEditing] = useState<CompanyDocument | null>(null);
  const load = useMutation({ mutationFn: () => api<CompanyDocument>(`/documents/${paper.id}`), onSuccess: setEditing, onError: (e) => toast.error(errorText(e)) });
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <button type="button" className="text-left text-primary underline underline-offset-4" onClick={() => open.mutate({ path: `/documents/${paper.id}/link` })}>{paper.title}</button>
      <ExpiryBadge expiry={paper.expiry} on={paper.expires_on} />
      {!paper.verified && <span className="text-xs text-amber-800">Not verified</span>}
      {paper.this_bid_only && <span className="text-xs text-muted-foreground">Only for this tender</span>}
      {can && <button type="button" className="text-xs text-primary underline" aria-label={`Details of ${paper.title}`} disabled={load.isPending} onClick={() => load.mutate()}>Details</button>}
      {editing && <DocumentDialog document={editing} onClose={() => setEditing(null)} />}
    </span>
  );
}

export function RequirementItem({ item: r, bidId }: { item: Requirement; bidId: number | string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const open = useOpenFile();
  const change = useChange();
  const [dialog, setDialog] = useState<"choose" | "edit" | "skip" | "upload" | null>(null);
  const close = () => { change.reset(); setDialog(null); };
  const run = (path: string, method: string, body?: unknown) => change.mutate({ path: `/requirements/${r.id}${path}`, method, body }, { onSuccess: close, onError: (e) => { if (!dialog) toast.error(errorText(e)); } });
  const add = useMutation({
    mutationFn: ({ file, share }: { file: File; share: boolean }) => upload(`/requirements/${r.id}/upload?share=${share}`, [file]),
    onSuccess: () => { client.invalidateQueries(); toast.success("Uploaded. Press Details to enter its expiry date and verify it."); setDialog(null); },
  });
  const keep = { name: r.name, doc_type: r.doc_type, mandatory: r.mandatory };
  const confirmed = r.documents.map((d) => d.id);
  const toConfirm = r.status === "confirm" ? r.suggestion : null;
  return (
    <li className="grid gap-2 px-5 py-3.5 lg:grid-cols-[1fr_1fr_20rem] lg:gap-4">
      <div className="min-w-0">
        <p className="font-medium break-words">{r.name}</p>
        <p className="text-xs text-muted-foreground">
          {r.type_label} · {r.mandatory ? "Compulsory" : "Optional"} · {({ pdf: "From the bid PDF", apify: "From GeM, by Fetch bids" }[r.source] ?? "Added by your team")}
          {r.source === "pdf" && !r.file_id && r.page != null && ` · page ${r.page}`}
          {r.file_id && r.page != null && <> · <button type="button" className="underline" onClick={() => open.mutate({ path: `/bids/${bidId}/documents/${r.file_id}/link`, page: r.page })}>page {r.page}</button></>}
        </p>
        {r.quote_found === false && <p className="text-xs text-amber-800">This wording was not found in the PDF&apos;s text. Check it by hand.</p>}
      </div>
      <div className="min-w-0 space-y-1">
        <RequirementBadge status={r.status} />
        {r.note && r.status !== "available" && <span className="ml-2 text-xs text-muted-foreground">{r.note}</span>}
        {r.documents.map((d) => <PaperLine key={d.id} paper={d} />)}
        {toConfirm && !confirmed.includes(toConfirm.id) && <PaperLine paper={toConfirm} />}
      </div>
      {can && (
        <div className="flex flex-wrap items-start gap-1.5 lg:justify-end">
          {toConfirm && <Button size="sm" disabled={change.isPending} onClick={() => run("/documents", "PUT", { document_ids: [...new Set([...confirmed, toConfirm.id])] })}>Yes, use this</Button>}
          {r.status !== "not_needed" && <Button size="sm" variant="outline" onClick={() => setDialog("upload")}>Upload</Button>}
          {r.status !== "not_needed" && <Button size="sm" variant="outline" onClick={() => setDialog("choose")}>Choose</Button>}
          {r.status === "not_needed"
            ? <Button size="sm" variant="outline" disabled={change.isPending} onClick={() => run("", "PUT", { ...keep, not_needed_reason: null })}>It is needed</Button>
            : <Button size="sm" variant="ghost" onClick={() => setDialog("skip")}>Not needed</Button>}
          <Button size="sm" variant="ghost" aria-label={`Edit ${r.name}`} onClick={() => setDialog("edit")}>Edit</Button>
        </div>
      )}
      {dialog === "skip" && <ReasonDialog title="Mark as not needed" description={`${r.name}. Say why, so others can check it.`} required pending={change.isPending} error={change.error} onConfirm={(reason) => run("", "PUT", { ...keep, not_needed_reason: reason })} onClose={close} />}
      {dialog === "edit" && <RequirementDialog bidId={bidId} item={r} onClose={close} />}
      {dialog === "choose" && <ChooseDialog item={r} pending={change.isPending} error={change.error} onSave={(ids) => run("/documents", "PUT", { document_ids: ids })} onClose={close} />}
      {dialog === "upload" && <UploadDialog item={r} pending={add.isPending} error={add.error} onUpload={(file, share) => add.mutate({ file, share })} onClose={() => { add.reset(); setDialog(null); }} />}
    </li>
  );
}

function UploadDialog({ item, pending, error, onUpload, onClose }: { item: Requirement; pending: boolean; error: unknown; onUpload: (file: File, share: boolean) => void; onClose: () => void }) {
  const [share, setShare] = useState(false);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>Upload a document</DialogTitle><DialogDescription>For: {item.name}. PDF, JPG or PNG.</DialogDescription></DialogHeader>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={share} onChange={(e) => setShare(e.target.checked)} />Also keep it in Documents, so other tenders can use it</label>
        {error != null && <ErrorState error={error} />}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
          <FileButton label="Choose file" name="Document file" variant="default" pending={pending} onPick={([file]) => onUpload(file, share)} />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ChooseDialog({ item, pending, error, onSave, onClose }: { item: Requirement; pending: boolean; error: unknown; onSave: (ids: number[]) => void; onClose: () => void }) {
  const library = useLibrary();
  const [chosen, setChosen] = useState(() => item.documents.map((d) => d.id));
  const [q, setQ] = useState("");
  const own = item.documents.filter((d) => d.this_bid_only);
  const words = q.trim().toLowerCase();
  const papers = [
    ...own.map((d) => ({ id: d.id, title: d.title, type_label: "Only for this tender", expiry: d.expiry, expires_on: d.expires_on, same: true })),
    ...(library.data ?? []).map((d) => ({ ...d, same: d.doc_type === item.doc_type })),
  ].filter((d) => chosen.includes(d.id) || `${d.title} ${d.type_label}`.toLowerCase().includes(words)).sort((a, b) => Number(b.same) - Number(a.same));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader><DialogTitle>Choose documents</DialogTitle><DialogDescription>For: {item.name}. You can choose more than one.</DialogDescription></DialogHeader>
        <Input aria-label="Search documents" placeholder="Search your documents" value={q} onChange={(e) => setQ(e.target.value)} />
        {library.isPending ? <Loading rows={3} /> : library.isError ? <ErrorState error={library.error} retry={library.refetch} /> : (
          <ul className="max-h-72 divide-y overflow-y-auto rounded-lg border">
            {papers.map((d) => (
              <li key={d.id}><label className="flex items-start gap-2 p-2">
                <input type="checkbox" className="mt-1" checked={chosen.includes(d.id)} onChange={(e) => setChosen(e.target.checked ? [...chosen, d.id] : chosen.filter((i) => i !== d.id))} />
                <span className="min-w-0 flex-1"><span className="block break-words">{d.title}</span><span className="text-xs text-muted-foreground">{d.type_label}</span></span>
                <ExpiryBadge expiry={d.expiry} on={d.expires_on} />
              </label></li>
            ))}
            {papers.length === 0 && <li className="px-5 py-3.5 text-muted-foreground">No document fits. Upload one instead.</li>}
          </ul>
        )}
        {error != null && <ErrorState error={error} />}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={pending || !library.isSuccess} onClick={() => onSave(chosen)}>{chosen.length ? `Use ${chosen.length} chosen` : "Use none"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function RequirementDialog({ bidId, item, onClose }: { bidId: number | string; item?: Requirement; onClose: () => void }) {
  const change = useChange();
  const send = (method: string, body?: unknown) => change.mutate({ path: item ? `/requirements/${item.id}` : `/bids/${bidId}/requirements`, method, body }, { onSuccess: onClose });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-3" onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          send(item ? "PUT" : "POST", { name: form.get("name"), doc_type: form.get("doc_type"), mandatory: form.get("mandatory") === "on", not_needed_reason: item?.not_needed_reason ?? null });
        }}>
          <DialogHeader><DialogTitle>{item ? "Edit requirement" : "Add requirement"}</DialogTitle></DialogHeader>
          <div className="space-y-1"><Label htmlFor="req-name">What the buyer asks for</Label><Input id="req-name" name="name" defaultValue={item?.name} required minLength={2} maxLength={300} /></div>
          <div className="space-y-1"><Label htmlFor="req-type">Kind of document</Label><TypeSelect id="req-type" name="doc_type" defaultValue={item?.doc_type ?? "other"} /></div>
          <label className="flex items-center gap-2"><input type="checkbox" name="mandatory" defaultChecked={item?.mandatory ?? true} />Compulsory</label>
          {change.isError && <ErrorState error={change.error} />}
          <DialogFooter>
            {item && <Button type="button" variant="ghost" className="mr-auto text-red-700" disabled={change.isPending} onClick={() => window.confirm(`Delete "${item.name}" from this tender?`) && send("DELETE")}>Delete</Button>}
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={change.isPending}>Save</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
