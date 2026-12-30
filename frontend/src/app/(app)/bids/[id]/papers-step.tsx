"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSignature, Plus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, Notice, Section } from "@/components/common";
import { useCan } from "@/components/me";
import { RequirementDialog, RequirementItem } from "@/components/requirements";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import type { Letter, Requirement } from "@/lib/types";
import { Packages } from "./packages";

/** The papers the buyer wants: first the ones to look at, then the missing ones, then what is ready. */
export function PapersStep({ id, go }: { id: string; go: (tab: string) => void }) {
  const can = useCan()("work_bids");
  const list = useQuery({ queryKey: ["requirements", id], queryFn: () => api<Requirement[]>(`/bids/${id}/requirements`) });
  const [adding, setAdding] = useState(false);
  if (list.isPending) return <Loading />;
  if (list.isError) return <ErrorState error={list.error} retry={list.refetch} />;
  const of = (...statuses: Requirement["status"][]) => list.data.filter((r) => statuses.includes(r.status));
  const missing = of("missing", "expired").sort((a, b) => Number(b.mandatory) - Number(a.mandatory));
  const settled = of("available", "not_needed").sort((a, b) => Number(b.status === "available") - Number(a.status === "available"));
  const add = can && <Button variant="outline" size="sm" onClick={() => setAdding(true)}><Plus aria-hidden />Add a paper</Button>;
  const compulsory = missing.some((r) => r.mandatory);
  return (
    <div className="space-y-5">
      {list.data.length === 0 ? (
        <Section title="Papers the buyer wants" action={add}>
          <Empty inside>No list yet. Add the bid PDF and the app lists them, or add each paper by hand.</Empty>
          {can && <p className="border-t px-5 py-3.5 text-center"><button type="button" className="font-medium text-primary hover:underline" onClick={() => go("documents")}>Go to the bid PDF</button></p>}
        </Section>
      ) : (
        <>
          {of("confirm").length > 0 && <Suggested key={of("confirm").map((r) => `${r.id}.${r.suggestion?.id}.${r.suggestion?.version_no}`).join()} id={id} items={of("confirm")} />}
          {missing.length > 0 && (
            <Section title={compulsory ? "Missing papers" : "Optional papers"} label="Missing papers" count={missing.length} description={compulsory ? "Upload each one, or choose one of our papers." : "The bid can go without these."}>
              <ul className="divide-y">{missing.map((r) => <RequirementItem key={r.id} item={r} bidId={id} />)}</ul>
            </Section>
          )}
          {settled.length > 0 && <Section title="Ready" label="Ready papers" count={settled.length}><ul className="divide-y">{settled.map((r) => <RequirementItem key={r.id} item={r} bidId={id} />)}</ul></Section>}
          {can && <p className="text-muted-foreground">Does the buyer want something that is not on this list? <button type="button" className="font-medium text-primary hover:underline" onClick={() => setAdding(true)}>Add a paper</button></p>}
        </>
      )}
      <LetterSection id={id} />
      {list.data.length > 0 && <Packages id={id} />}
      {adding && <RequirementDialog bidId={id} onClose={() => setAdding(false)} />}
    </div>
  );
}

/** The app found one of our papers for each of these. A person looks at them and settles all with one press. */
function Suggested({ id, items }: { id: string; items: Requirement[] }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const [ticks, setTicks] = useState<Record<number, boolean>>({});
  const on = (r: Requirement) => ticks[r.id] ?? r.sure;
  const chosen = items.filter((r) => on(r) && r.suggestion);
  const use = useMutation({
    mutationFn: () => api(`/bids/${id}/requirements/confirm`, { method: "POST", body: { items: chosen.map((r) => ({ requirement_id: r.id, document_id: r.suggestion!.id, version_no: r.suggestion!.version_no })) } }),
    onSuccess: () => toast.success(chosen.length === 1 ? "1 paper is ready." : `${chosen.length} papers are ready.`),
    onError: (e) => toast.error(errorText(e)),
    onSettled: () => client.invalidateQueries(),
  });
  return (
    <Section title="We found these for you" label="Papers to check" count={items.length} description="Press a paper to look at it. The app ticked the ones it is sure are the right kind.">
      <ul className="divide-y">{items.map((r) => <RequirementItem key={r.id} item={r} bidId={id} tick={can ? { on: on(r), set: (yes) => setTicks({ ...ticks, [r.id]: yes }) } : undefined} />)}</ul>
      {can && (
        <div className="sticky bottom-14 flex flex-wrap items-center gap-3 border-t bg-card px-5 py-3.5 lg:bottom-0">
          <Button size="lg" className="max-sm:w-full" disabled={!chosen.length || use.isPending} onClick={() => use.mutate()}>{chosen.length === 0 ? "Tick the papers to use" : chosen.length === 1 ? "Use the ticked paper" : `Use the ${chosen.length} ticked papers`}</Button>
          {chosen.length < items.length && <button type="button" className="font-medium text-primary hover:underline" onClick={() => setTicks(Object.fromEntries(items.map((r) => [r.id, true])))}>Tick all {items.length}</button>}
        </div>
      )}
    </Section>
  );
}

function LetterSection({ id }: { id: string }) {
  const letter = useQuery({ queryKey: ["letter", id], queryFn: () => api<Letter>(`/bids/${id}/letter`) });
  const [open, setOpen] = useState(false);
  const can = useCan()("work_bids");
  if (letter.isPending) return <Loading rows={2} />;
  if (letter.isError) return <ErrorState error={letter.error} retry={letter.refetch} />;
  const l = letter.data;
  if (!l.saved && !l.terms && !open) return can ? <p className="text-muted-foreground">Must you accept added terms of the buyer in writing? <button type="button" className="font-medium text-primary hover:underline" onClick={() => setOpen(true)}>Write the letter</button></p> : null;
  return (
    <section aria-label="Letter for the buyer's added terms" className="panel space-y-3 p-5">
      <div className="flex flex-wrap items-center gap-3">
        <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><FileSignature className="size-4.5" /></span>
        <div className="min-w-0 flex-1 basis-72">
          <h2 className="font-semibold">Letter to accept the buyer&apos;s added terms (ATC)</h2>
          <p className="text-muted-foreground">{l.saved ? "Saved. Print it, sign and stamp it, then upload the signed copy above." : l.terms ? `The app wrote a draft with the ${l.terms} added terms from the PDF. Read it, then save it.` : "No added terms were found. You can type them in."}</p>
        </div>
        {can && !open && <Button variant="outline" onClick={() => setOpen(true)}>{l.saved ? "Edit letter" : "Read the draft"}</Button>}
        {l.saved && l.has_letterhead && !open && <a href={`/api/bids/${id}/letter.pdf`} download className={buttonVariants()}>Download letter (PDF)</a>}
      </div>
      {!l.has_letterhead && <Notice>The letter can be printed once an admin has entered your company&apos;s letterhead under Settings.</Notice>}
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
