"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Tag, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, PageHeader, Section, selectClass, Toggle } from "@/components/common";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { Keyword, KeywordList, Profile, Scoring } from "@/lib/types";
import { cn } from "@/lib/utils";

const list = (text: FormDataEntryValue | null) => String(text ?? "").split(/[,\n]/).map((v) => v.trim()).filter(Boolean);

export default function KeywordsPage() {
  const client = useQueryClient();
  const can = useCan();
  const [editing, setEditing] = useState<Keyword | "new" | null>(null);
  const keywords = useQuery({ queryKey: ["keywords"], queryFn: () => api<KeywordList>("/keywords"), refetchInterval: (q) => (q.state.data?.scoring_pending ? 1500 : false) });
  const pending = keywords.data?.scoring_pending ?? false;
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !pending) for (const key of ["bids", "score", "dashboard"]) client.invalidateQueries({ queryKey: [key] });
    was.current = pending;
  }, [pending, client]);
  const change = useMutation({
    mutationFn: ({ k, remove }: { k: Keyword; remove?: boolean }) => api(`/keywords/${k.id}`, remove ? { method: "DELETE" } : { method: "PUT", body: { text: k.text, category: k.category, match: k.match, exclude: k.exclude, enabled: !k.enabled } }),
    onSettled: () => client.invalidateQueries({ queryKey: ["keywords"] }),
    onError: (e) => toast.error(errorText(e)),
  });
  return (
    <div className="space-y-5">
      <PageHeader title="Keywords & Criteria" description="What you look for, and how every tender is scored from 0 to 100." />
      {keywords.isPending ? <Loading /> : keywords.isError ? <ErrorState error={keywords.error} retry={keywords.refetch} /> : (
        <Section
          title="Keywords"
          count={keywords.data.items.length}
          description={<span aria-live="polite">{pending ? "Updating matches and scores…" : "Tenders that match an active keyword appear first in the inbox."}</span>}
          action={can("work_bids") && <Button size="sm" onClick={() => setEditing("new")}><Plus aria-hidden />Add keyword</Button>}
        >
          {keywords.data.items.length === 0 ? <Empty inside icon={Tag}>No keywords yet. Add the products you sell.</Empty> : (
            <ul className="divide-y">
              {keywords.data.items.map((k) => (
                <li key={k.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3.5">
                  <span aria-hidden className={cn("grid size-9 shrink-0 place-items-center rounded-lg", k.enabled ? "bg-indigo-50 text-indigo-600" : "bg-muted text-muted-foreground")}><Tag className="size-4" /></span>
                  <div className="min-w-0 flex-1 basis-60 space-y-1">
                    <p className="flex flex-wrap items-center gap-x-2 gap-y-1"><span className={cn("font-medium break-words", !k.enabled && "text-muted-foreground")}>{k.text}</span>{k.category && <Chip>{k.category}</Chip>}{!k.enabled && <span className="text-xs text-muted-foreground">(off)</span>}</p>
                    <p className="text-xs text-muted-foreground">{[k.match === "exact" ? "Exact word" : "Contains", k.enabled ? `${formatNumber(k.bids)} ${k.bids === 1 ? "tender matches" : "tenders match"}` : null].filter(Boolean).join(" · ")}</p>
                    {k.exclude.length > 0 && <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">Leave out: {k.exclude.map((word) => <Chip key={word} tone="red">{word}</Chip>)}</p>}
                  </div>
                  {can("work_bids") && (
                    <div className="ml-auto flex items-center gap-1">
                      <Toggle on={k.enabled} disabled={change.isPending} aria-label={`Use the keyword ${k.text}`} title={k.enabled ? "Turn off" : "Turn on"} className="mr-2" onClick={() => change.mutate({ k })} />
                      <Button size="icon-sm" variant="ghost" title="Edit" aria-label={`Edit ${k.text}`} onClick={() => setEditing(k)}><Pencil aria-hidden /></Button>
                      <Button size="icon-sm" variant="ghost" className="text-red-700" title="Delete" disabled={change.isPending} aria-label={`Delete ${k.text}`} onClick={() => window.confirm(`Delete the keyword "${k.text}"? No tender is deleted.`) && change.mutate({ k, remove: true })}><Trash2 aria-hidden /></Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Section>
      )}
      <Criteria />
      {editing && <KeywordDialog keyword={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function KeywordDialog({ keyword, onClose }: { keyword: Keyword | null; onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) => api(keyword ? `/keywords/${keyword.id}` : "/keywords", { method: keyword ? "PUT" : "POST", body: { text: form.get("text"), category: form.get("category"), match: form.get("match"), exclude: list(form.get("exclude")), enabled: keyword?.enabled ?? true } }),
    onSuccess: () => { client.invalidateQueries({ queryKey: ["keywords"] }); toast.success("Keyword saved."); onClose(); },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader><DialogTitle>{keyword ? "Edit keyword" : "Add keyword"}</DialogTitle></DialogHeader>
          <div className="space-y-1"><Label htmlFor="text">Keyword</Label><Input id="text" name="text" defaultValue={keyword?.text} required minLength={2} maxLength={100} /></div>
          <div className="space-y-1"><Label htmlFor="match">How to match</Label>
            <select id="match" name="match" className={`${selectClass} w-full`} defaultValue={keyword?.match ?? "contains"}>
              <option value="contains">Contains: “sofa” also finds “sofabed”</option>
              <option value="exact">Exact word: “sofa” finds “sofa” and “sofas” only</option>
            </select>
          </div>
          <div className="space-y-1"><Label htmlFor="exclude">Leave out tenders containing (optional, separated by commas)</Label><Textarea id="exclude" name="exclude" defaultValue={keyword?.exclude.join(", ")} placeholder="repair, branded" /></div>
          <div className="space-y-1"><Label htmlFor="category">Category (optional)</Label><Input id="category" name="category" defaultValue={keyword?.category ?? ""} maxLength={80} placeholder="Furniture" /></div>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" disabled={save.isPending}>Save keyword</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const RULES: [keyof Scoring["weights"], string, string][] = [
  ["keyword", "Keyword match", "An active keyword matches the items"],
  ["category", "Product category", "How many of the items are our product lines: half of them earns half the points"],
  ["location", "Location", "Delivery is in a state we serve"],
  ["turnover", "Minimum turnover", "Our turnover meets the bid's minimum"],
  ["experience", "Past experience", "Our years of experience meet the bid's minimum"],
  ["eligibility", "OEM authorisation", "Not asked for, or we have it"],
  ["delivery", "Delivery time", "The bid allows at least the days we need"],
  ["emd", "EMD amount", "No EMD, MSE exemption, or within our limit"],
];
const NUMBERS: [keyof Profile, string, string][] = [
  ["yearly_turnover", "Yearly turnover (₹)", "0.01"],
  ["experience_years", "Years of experience", "1"],
  ["max_emd", "Largest EMD we accept (₹)", "0.01"],
  ["min_delivery_days", "Days we need to deliver", "1"],
];
const CHOICES: [keyof Profile, string][] = [["has_oem_authorisation", "We have OEM authorisation"], ["is_mse", "We are a registered MSE"]];

function Criteria() {
  const scoring = useQuery({ queryKey: ["scoring"], queryFn: () => api<Scoring>("/scoring") });
  if (scoring.isPending) return <Loading />;
  if (scoring.isError) return <ErrorState error={scoring.error} retry={scoring.refetch} />;
  return <CriteriaForm data={scoring.data} />;
}

function CriteriaForm({ data }: { data: Scoring }) {
  const client = useQueryClient();
  const can = useCan();
  const [weights, setWeights] = useState(data.weights);
  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const profile: Record<string, unknown> = { product_lines: list(form.get("product_lines")), states: list(form.get("states")) };
      // Money stays as text, so no precision is lost.
      for (const [name] of NUMBERS) profile[name] = form.get(name) || null;
      for (const [name] of CHOICES) profile[name] = form.get(name) === "" ? null : form.get(name) === "yes";
      return api<Scoring>("/scoring", { method: "PUT", body: { profile, weights } });
    },
    onSuccess: (saved) => { client.setQueryData(["scoring"], saved); client.invalidateQueries({ queryKey: ["keywords"] }); toast.success("Saved. Scores are being updated."); },
  });
  const p = data.profile;
  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
      <fieldset disabled={!can("manage_settings") || save.isPending} className="space-y-5">
        <Section title="Company profile" description={<>Used by the rules below. Leave a box empty if you are not sure: the rule will say “Needs info”.{!can("manage_settings") && " Only an admin can change this."}</>}>
          <div className="grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1 sm:col-span-2"><Label htmlFor="product_lines">Product lines (separated by commas)</Label><Textarea id="product_lines" name="product_lines" defaultValue={p.product_lines.join(", ")} placeholder="sofa, chair, table, almirah" /></div>
            <div className="space-y-1 sm:col-span-2"><Label htmlFor="states">States we serve (separated by commas)</Label><Textarea id="states" name="states" defaultValue={p.states.join(", ")} placeholder="Gujarat, Rajasthan" /></div>
            {NUMBERS.map(([name, label, step]) => <div key={name} className="space-y-1"><Label htmlFor={name}>{label}</Label><Input id={name} name={name} type="number" min={0} step={step} defaultValue={(p[name] as string | number | null) ?? ""} /></div>)}
            {CHOICES.map(([name, label]) => <div key={name} className="space-y-1"><Label htmlFor={name}>{label}</Label><select id={name} name={name} className={`${selectClass} w-full`} defaultValue={p[name] === null ? "" : p[name] ? "yes" : "no"}><option value="">Not entered</option><option value="yes">Yes</option><option value="no">No</option></select></div>)}
          </div>
        </Section>
        <Section title="Scoring criteria" description="High is 80 or more. Medium is 50 to 79. Low is under 50." action={<Chip dot tone={total === 100 ? "green" : "red"}>{total} of 100 points</Chip>}>
          <ul className="divide-y">
            {RULES.map(([key, name, what]) => (
              <li key={key} className="flex items-center gap-3 px-5 py-3.5">
                <span className="min-w-0 flex-1"><span className="block font-medium">{name}</span><span className="text-xs text-muted-foreground">{what}</span></span>
                <span aria-hidden className="h-1.5 w-32 overflow-hidden rounded-full bg-muted max-sm:hidden"><span className="block h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Math.max(0, weights[key]))}%` }} /></span>
                <Input aria-label={`Points for ${name}`} className="w-20" type="number" min={0} max={100} required value={weights[key]} onChange={(e) => setWeights({ ...weights, [key]: Number(e.target.value) })} />
              </li>
            ))}
          </ul>
          {(save.isError || can("manage_settings")) && (
            <div className="space-y-3 border-t px-5 py-4">
              {save.isError && <ErrorState error={save.error} />}
              {can("manage_settings") && <Button type="submit" disabled={total !== 100}>Save profile and criteria</Button>}
            </div>
          )}
        </Section>
      </fieldset>
    </form>
  );
}
