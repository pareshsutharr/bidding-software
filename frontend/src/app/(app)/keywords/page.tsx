"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Tag, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, PageHeader, Section, selectClass, Toggle } from "@/components/common";
import { readList } from "@/components/field";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { Keyword, KeywordList } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function KeywordsPage() {
  const client = useQueryClient();
  const can = useCan();
  const [editing, setEditing] = useState<Keyword | "new" | null>(null);
  const keywords = useQuery({ queryKey: ["keywords"], queryFn: () => api<KeywordList>("/keywords"), refetchInterval: (q) => (q.state.data?.scoring_pending ? 1500 : false) });
  const pending = keywords.data?.scoring_pending ?? false;
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !pending) for (const key of ["bids", "score", "home"]) client.invalidateQueries({ queryKey: [key] });
    was.current = pending;
  }, [pending, client]);
  const change = useMutation({
    mutationFn: ({ k, remove }: { k: Keyword; remove?: boolean }) => api(`/keywords/${k.id}`, remove ? { method: "DELETE" } : { method: "PUT", body: { text: k.text, category: k.category, match: k.match, exclude: k.exclude, enabled: !k.enabled } }),
    onSettled: () => client.invalidateQueries({ queryKey: ["keywords"] }),
    onError: (e) => toast.error(errorText(e)),
  });
  return (
    <div className="space-y-5">
      <PageHeader title="Keywords" description="The app looks for bids with these words, on GeM and in the files you upload." />
      {keywords.isPending ? <Loading /> : keywords.isError ? <ErrorState error={keywords.error} retry={keywords.refetch} /> : (
        <Section
          title="Your keywords"
          label="Keywords"
          count={keywords.data.items.length}
          description={<span aria-live="polite">{pending ? "Updating matches and scores…" : "Turn a keyword off to stop looking for it. No bid is deleted."}</span>}
          action={can("work_bids") && <Button size="sm" onClick={() => setEditing("new")}><Plus aria-hidden />Add keyword</Button>}
        >
          {keywords.data.items.length === 0 ? <Empty inside icon={Tag}>No keywords yet. Add the products you sell.</Empty> : (
            <ul className="divide-y">
              {keywords.data.items.map((k) => (
                <li key={k.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3.5">
                  <span aria-hidden className={cn("grid size-9 shrink-0 place-items-center rounded-lg", k.enabled ? "bg-indigo-50 text-indigo-600" : "bg-muted text-muted-foreground")}><Tag className="size-4" /></span>
                  <div className="min-w-0 flex-1 basis-60 space-y-1">
                    <p className="flex flex-wrap items-center gap-x-2 gap-y-1"><span className={cn("font-medium break-words", !k.enabled && "text-muted-foreground")}>{k.text}</span>{k.category && <Chip>{k.category}</Chip>}{!k.enabled && <span className="text-xs text-muted-foreground">(off)</span>}</p>
                    <p className="text-xs text-muted-foreground">{[k.match === "exact" ? "Exact word" : "Contains", k.enabled ? `${formatNumber(k.bids)} ${k.bids === 1 ? "bid matches" : "bids match"}` : null].filter(Boolean).join(" · ")}</p>
                    {k.exclude.length > 0 && <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">Leave out: {k.exclude.map((word) => <Chip key={word} tone="red">{word}</Chip>)}</p>}
                  </div>
                  {can("work_bids") && (
                    <div className="ml-auto flex items-center gap-1">
                      <Toggle on={k.enabled} disabled={change.isPending} aria-label={`Use the keyword ${k.text}`} title={k.enabled ? "Turn off" : "Turn on"} className="mr-2" onClick={() => change.mutate({ k })} />
                      <Button size="icon-sm" variant="ghost" title="Edit" aria-label={`Edit ${k.text}`} onClick={() => setEditing(k)}><Pencil aria-hidden /></Button>
                      <Button size="icon-sm" variant="ghost" className="text-red-700" title="Delete" disabled={change.isPending} aria-label={`Delete ${k.text}`} onClick={() => window.confirm(`Delete the keyword "${k.text}"? No bid is deleted.`) && change.mutate({ k, remove: true })}><Trash2 aria-hidden /></Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Section>
      )}
      {editing && <KeywordDialog keyword={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function KeywordDialog({ keyword, onClose }: { keyword: Keyword | null; onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) => api(keyword ? `/keywords/${keyword.id}` : "/keywords", { method: keyword ? "PUT" : "POST", body: { text: form.get("text"), category: form.get("category"), match: form.get("match"), exclude: readList(form.get("exclude")), enabled: keyword?.enabled ?? true } }),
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
          <div className="space-y-1"><Label htmlFor="exclude">Leave out bids containing (optional, separated by commas)</Label><Textarea id="exclude" name="exclude" defaultValue={keyword?.exclude.join(", ")} placeholder="repair, branded" /></div>
          <div className="space-y-1"><Label htmlFor="category">Category (optional)</Label><Input id="category" name="category" defaultValue={keyword?.category ?? ""} maxLength={80} placeholder="Furniture" /></div>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" disabled={save.isPending}>Save keyword</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
