"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, Section } from "@/components/common";
import { RequirementDialog, RequirementItem } from "@/components/requirements";
import { useCan } from "@/components/shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { Letter, Requirement } from "@/lib/types";
import { cn } from "@/lib/utils";

export const useRequirements = (id: string) => useQuery({ queryKey: ["requirements", id], queryFn: () => api<Requirement[]>(`/bids/${id}/requirements`) });

export function RequirementsTab({ id }: { id: string }) {
  const can = useCan()("work_bids");
  const list = useRequirements(id);
  const [adding, setAdding] = useState(false);
  const [onlyOpen, setOnlyOpen] = useState(false);
  if (list.isPending) return <Loading />;
  if (list.isError) return <ErrorState error={list.error} retry={list.refetch} />;
  const waiting = list.data.filter((r) => r.status !== "available" && r.status !== "not_needed");
  const shown = onlyOpen ? waiting : list.data;
  return (
    <div className="space-y-5">
      <Section
        title="Documents the buyer asks for"
        description={`${list.data.length - waiting.length} of ${list.data.length} settled`}
        action={
          <span className="flex flex-wrap items-center gap-x-4 gap-y-2">
            {list.data.length > 0 && <label className="flex items-center gap-2"><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />Only what is still open</label>}
            {can && <Button size="sm" onClick={() => setAdding(true)}>Add requirement</Button>}
          </span>
        }
      >
        {list.data.length === 0 ? <Empty inside>No list yet. On the Documents tab, add the bid PDF from GeM, or add each document by hand.</Empty>
          : shown.length === 0 ? <Empty inside>Everything is settled.</Empty>
          : <ul className="divide-y">{shown.map((r) => <RequirementItem key={r.id} item={r} bidId={id} />)}</ul>}
      </Section>
      <LetterSection id={id} />
      {adding && <RequirementDialog bidId={id} onClose={() => setAdding(false)} />}
    </div>
  );
}

function LetterSection({ id }: { id: string }) {
  const letter = useQuery({ queryKey: ["letter", id], queryFn: () => api<Letter>(`/bids/${id}/letter`) });
  const [open, setOpen] = useState(false);
  const can = useCan()("work_bids");
  if (letter.isPending) return <Loading rows={2} />;
  if (letter.isError) return <ErrorState error={letter.error} retry={letter.refetch} />;
  const l = letter.data;
  return (
    <section aria-label="Letter for the buyer's added terms" className="panel space-y-2 p-5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex-1 basis-72">
          <h2 className="font-semibold">Letter for the buyer&apos;s added terms (ATC)</h2>
          <p className="text-muted-foreground">{l.saved ? "Saved. Print it, sign and stamp it, then upload the signed copy above." : l.terms ? `A draft with the ${l.terms} added terms found in the PDF is ready. Check it before you save.` : "No added terms were found yet. You can type them in."}</p>
        </div>
        {can && !open && <Button size="sm" variant="outline" onClick={() => setOpen(true)}>{l.saved ? "Edit letter" : "Write letter"}</Button>}
        {l.saved && l.has_letterhead && !open && <a href={`/api/bids/${id}/letter.pdf`} download className={cn(buttonVariants({ size: "sm" }))}>Download letter (PDF)</a>}
      </div>
      {!l.has_letterhead && <p className="text-amber-800">An admin must enter your company&apos;s letterhead in Settings before the PDF can be made.</p>}
      {open && <LetterForm id={id} letter={l} onClose={() => setOpen(false)} />}
    </section>
  );
}

function LetterForm({ id, letter, onClose }: { id: string; letter: Letter; onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) => api(`/bids/${id}/letter`, { method: "PUT", body: { title: form.get("title"), body: form.get("body") } }),
    onSuccess: () => { client.invalidateQueries(); toast.success("Letter saved. The signed copy is now on the list."); onClose(); },
  });
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
      <div className="space-y-1"><Label htmlFor="letter-title">Heading</Label><Input id="letter-title" name="title" defaultValue={letter.title} required minLength={2} maxLength={200} /></div>
      <div className="space-y-1"><Label htmlFor="letter-body">Text</Label><Textarea id="letter-body" name="body" defaultValue={letter.body} required rows={14} maxLength={50_000} /></div>
      <p className="text-xs text-muted-foreground">By signing this letter your company accepts these terms, so read each one. The app never adds a signature.</p>
      {save.isError && <ErrorState error={save.error} />}
      <div className="flex gap-2"><Button type="submit" disabled={save.isPending}>Save letter</Button><Button type="button" variant="outline" onClick={onClose}>Cancel</Button></div>
    </form>
  );
}
