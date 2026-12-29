"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, selectClass, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { CompanyDocument, DocumentType, Expiry } from "@/lib/types";

export const useDocumentTypes = () =>
  useQuery({ queryKey: ["document-types"], queryFn: () => api<DocumentType[]>("/document-types"), staleTime: Infinity });
export const useLibrary = () => useQuery({ queryKey: ["documents"], queryFn: () => api<CompanyDocument[]>("/documents") });

export function TypeSelect({ id, name, defaultValue }: { id: string; name: string; defaultValue: string }) {
  const types = useDocumentTypes();
  const groups = [...new Set(types.data?.map((t) => t.category))];
  // The key makes the choice appear again once the list has loaded.
  return (
    <select key={String(types.isSuccess)} id={id} name={name} defaultValue={defaultValue} className={`${selectClass} w-full`} required>
      {groups.map((g) => (
        <optgroup key={g} label={g}>
          {types.data!.filter((t) => t.category === g).map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
        </optgroup>
      ))}
    </select>
  );
}

const EXPIRY: Record<Expiry, Tone> = { valid: "green", soon: "amber", expired: "red", none: "slate", unknown: "amber" };
export function ExpiryBadge({ expiry, on }: { expiry: Expiry; on: string | null }) {
  const text = expiry === "none" ? "Does not expire" : expiry === "unknown" || !on ? "Expiry not entered" : `${expiry === "expired" ? "Expired" : expiry === "soon" ? "Expires soon:" : "Valid until"} ${formatDate(on)}`;
  return <Chip dot tone={EXPIRY[expiry]}>{text}</Chip>;
}

export function DocumentDialog({ document: d, onClose }: { document: CompanyDocument; onClose: () => void }) {
  const client = useQueryClient();
  const types = useDocumentTypes(); // saving before this list is here would send no kind
  const [never, setNever] = useState(d.no_expiry);
  const save = useMutation({
    mutationFn: async ({ form, verify }: { form: FormData; verify: boolean }) => {
      const saved = await api<CompanyDocument>(`/documents/${d.id}`, {
        method: "PUT",
        body: { title: form.get("title"), doc_type: form.get("doc_type"), state: form.get("state") || null, expires_on: never ? null : form.get("expires_on") || null, no_expiry: never },
      });
      // The version this dialog was opened with is the one the person looked at.
      return verify ? api<CompanyDocument>(`/documents/${d.id}/verify`, { method: "POST", body: { verified: true, version_no: d.version_no } }) : saved;
    },
    onSettled: () => client.invalidateQueries(),
    onSuccess: (saved) => {
      toast.success(saved.verified_at ? "Saved and verified." : "Document saved.");
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate({ form: new FormData(e.currentTarget), verify: (e.nativeEvent as SubmitEvent).submitter?.id === "save-verify" }); }}>
          <DialogHeader>
            <DialogTitle>Document details</DialogTitle>
            {!d.verified_at && <DialogDescription>Open the paper and check it before you verify it.</DialogDescription>}
            {d.verified_at && <DialogDescription>If you change the kind, state or expiry, someone must verify it again.</DialogDescription>}
          </DialogHeader>
          <div className="space-y-1"><Label htmlFor="title">Name</Label><Input id="title" name="title" defaultValue={d.title} required minLength={2} maxLength={200} /></div>
          <div className="space-y-1"><Label htmlFor="doc_type">Kind of document</Label><TypeSelect id="doc_type" name="doc_type" defaultValue={d.doc_type} /></div>
          <div className="space-y-1"><Label htmlFor="expires_on">Expiry date</Label><Input id="expires_on" name="expires_on" type="date" defaultValue={d.expires_on ?? ""} disabled={never} /></div>
          <label className="flex items-center gap-2"><input type="checkbox" checked={never} onChange={(e) => setNever(e.target.checked)} />Does not expire</label>
          <div className="space-y-1"><Label htmlFor="state">State (for an office proof)</Label><Input id="state" name="state" defaultValue={d.state ?? ""} maxLength={80} placeholder="For example: Gujarat" /></div>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant={d.verified_at ? "default" : "outline"} disabled={save.isPending || !types.isSuccess}>Save</Button>
            {!d.verified_at && <Button id="save-verify" type="submit" disabled={save.isPending || !types.isSuccess}>Save and verify</Button>}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
