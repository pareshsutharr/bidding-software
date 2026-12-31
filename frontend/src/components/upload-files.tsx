"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileUp } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { Scan, Upload, Wait } from "@/lib/types";
import { cn } from "@/lib/utils";

type Result = { accepted: number[]; rejected: { filename: string; error: string }[] };
const LABELS = { queued: "Waiting", processing: "Reading", needs_bid_number: "Needs bid number", done: "Done", failed: "Failed", dismissed: "Dismissed" };
const TONES: Record<Upload["status"], Tone> = { queued: "slate", processing: "indigo", needs_bid_number: "red", done: "green", failed: "red", dismissed: "slate" };

/** How long until the next look at these files, in milliseconds. Soon while one is worked on; a file that only waits for a held AI does not count. */
export function nextLook(items: Pick<Upload, "status" | "reading">[], wait: Wait | null) {
  const busy = items.some((i) => i.status === "queued" || i.status === "processing" || i.reading === "running" || (i.reading === "queued" && !wait));
  return busy && wait?.cause !== "computer" ? 1500 : 10_000;
}

/** A box to drop files on. `read` lets AI read each bid PDF as soon as it is filed. */
export function UploadBox({ title, accept, label, read = false, children }: { title: string; accept: string; label: string; read?: boolean; children?: React.ReactNode }) {
  const client = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const send = useMutation({
    mutationFn: (files: File[]) => {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      if (read) form.append("read", "yes");
      return api<Result>("/uploads", { method: "POST", body: form });
    },
    onSettled: async () => {
      await client.cancelQueries({ queryKey: ["uploads"] }); // a list that is still on its way does not have the new files
      return client.invalidateQueries({ queryKey: ["uploads"] });
    },
  });
  const pick = (files: FileList | null) => {
    if (files?.length && !send.isPending) send.mutate([...files]);
    if (input.current) input.current.value = "";
  };
  return (
    <>
      <div
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); pick(e.dataTransfer.files); }}
        className={cn("flex flex-col items-center gap-3 rounded-xl border-2 border-dashed bg-card px-6 py-10 text-center transition-colors", dragging && "border-primary bg-accent")}
      >
        <span aria-hidden className="grid size-11 place-items-center rounded-xl bg-indigo-50 text-indigo-600"><FileUp className="size-5" /></span>
        <p className="font-medium">{title}</p>
        <input ref={input} type="file" multiple accept={accept} className="sr-only" aria-label={label} tabIndex={-1} onChange={(e) => pick(e.target.files)} />
        <Button disabled={send.isPending} onClick={() => input.current?.click()}>{send.isPending ? "Uploading…" : "Choose files"}</Button>
        {children}
      </div>
      {send.isError && <div className="mt-3"><ErrorState error={send.error} /></div>}
      {!!send.data?.rejected.length && (
        <div role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 p-3 text-red-900">
          <p className="font-medium">These files were not accepted:</p>
          <ul>{send.data.rejected.map((r, i) => <li key={i}>{r.filename}: {r.error}</li>)}</ul>
        </div>
      )}
    </>
  );
}

const count = (n: number, one: string, many = `${one}s`) => `${formatNumber(n)} ${n === 1 ? one : many}`;
/** "9 pages: 50 details, 5 items, 6 documents to give, 4 terms". */
export const scanSummary = (s: Scan) => `${count(s.pages, "page")}: ${count(s.details, "detail")}, ${count(s.items, "item")}, ${count(s.papers, "document")} to give, ${count(s.terms, "term")}`;

function state(item: Upload, wait: Wait | null): [Tone, string] {
  const { scan } = item.result;
  if (item.status !== "done" || !(scan || item.reading)) return [TONES[item.status], LABELS[item.status]];
  if (item.reading === "running") return ["indigo", "AI is reading"];
  if (item.reading === "queued") return [wait ? "amber" : "indigo", "Waiting for AI"];
  if (item.reading === "succeeded" || (scan && "pages" in scan)) return ["green", "Read"];
  return ["amber", item.ocr === "done" ? "Read by OCR" : "Filed, not read"];
}

/** One uploaded file, what became of it, and what a person can do about it. */
export function UploadRow({ item, wait }: { item: Upload; wait: Wait | null }) {
  const client = useQueryClient();
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api(`/uploads/${item.id}/${path}`, { method: "POST", body }),
    onSuccess: () => client.invalidateQueries(),
    onError: (e) => toast.error(errorText(e)),
  });
  const { result: r } = item;
  const attention = item.status === "failed" || item.status === "needs_bid_number";
  const [tone, label] = state(item, wait);
  const held = item.reading === "queued" || (item.status === "queued" && wait?.cause === "computer");
  return (
    <li className="space-y-2 px-5 py-3.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="min-w-0 flex-1 basis-60">
          <span className="block truncate font-medium">{item.filename}</span>
          <span className="text-xs text-muted-foreground">{formatDateTime(item.created_at)}</span>
        </span>
        <Chip dot tone={tone}>{label}</Chip>
        {item.bid_id && <Link className="font-medium text-primary hover:underline" href={`/bids/${item.bid_id}`}>{r.bid_number}</Link>}
        {item.kind === "bid_list" && item.status === "done" && (
          <span className="text-xs">{r.created ?? 0} new · {r.updated ?? 0} changed · {r.unchanged ?? 0} unchanged · {r.failed ?? 0} failed</span>
        )}
        {item.status === "failed" && <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ path: "retry" })}>Try again</Button>}
        {attention && <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => act.mutate({ path: "dismiss" })}>Dismiss</Button>}
      </div>
      {item.error && <p className="text-red-800">{item.error}</p>}
      {item.status === "done" && r.scan && ("pages" in r.scan
        ? <><p className="text-xs text-muted-foreground">{scanSummary(r.scan)}</p>{r.scan.warnings.map((w) => <p key={w} className="text-xs text-amber-800">{w}</p>)}</>
        : item.reading !== "succeeded" && <p className="text-xs text-amber-800">{r.scan.problem}</p>)}
      {item.status === "done" && item.ocr === "done" && item.reading !== "succeeded" && <p className="text-xs">Its pages were read by OCR. Open the bid and check them.</p>}
      {held && (item.reading_problem ?? wait) && <p className="text-xs text-amber-800">{item.reading_problem ?? `${wait!.why} ${wait!.then}`}</p>}
      {!held && item.reading_problem && <p className="text-xs text-amber-800">{item.reading_problem}</p>}
      {!!r.errors?.length && (
        <details>
          <summary className="cursor-pointer">Show rows that could not be read</summary>
          <ul className="mt-1 list-disc pl-5">{r.errors.map((e) => <li key={e}>{e}</li>)}</ul>
        </details>
      )}
      {item.status === "needs_bid_number" && item.ocr === "waiting" && <p role="status" className="text-xs text-sky-900">Looking for the number by OCR, in case this is a scan…</p>}
      {item.status === "needs_bid_number" && item.ocr_number && <p className="text-xs font-medium text-amber-800">The number below was read by OCR. Please check it against the PDF, then save.</p>}
      {item.status === "needs_bid_number" && (
        <form key={item.ocr_number} className="flex max-w-md gap-2" onSubmit={(e) => { e.preventDefault(); act.mutate({ path: "bid-number", body: { bid_number: new FormData(e.currentTarget).get("bid_number") } }); }}>
          <Input name="bid_number" aria-label={`Bid number for ${item.filename}`} placeholder="GEM/2026/B/1234567" defaultValue={item.ocr_number ?? ""} required />
          <Button type="submit" disabled={act.isPending}>Save</Button>
        </form>
      )}
    </li>
  );
}
