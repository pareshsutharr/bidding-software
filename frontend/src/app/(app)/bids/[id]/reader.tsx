"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useEffect, useRef } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, Section } from "@/components/common";
import { FileButton, useOpenFile } from "@/components/files";
import { useCan } from "@/components/me";
import { scanSummary } from "@/components/upload-files";
import { Button } from "@/components/ui/button";
import { api, errorText, upload } from "@/lib/api";
import { formatDateTime, formatDollars, formatSize } from "@/lib/format";
import type { BidDetail, Read, Reads, ScannedFile, ScanResult, Wait } from "@/lib/types";

const busy = (r: Read) => r.status === "queued" || r.status === "running";

const useReads = (id: string) =>
  useQuery({ queryKey: ["reads", id], queryFn: () => api<Reads>(`/bids/${id}/reads`), refetchInterval: (q) => (!q.state.data?.items.some(busy) ? false : q.state.data.wait && !q.state.data.items.some((r) => r.status === "running") ? 30_000 : 2000) });

/** The files of this bid with pages that are a scan. */
export const useScanned = (id: string) =>
  useQuery({ queryKey: ["scanned", id], queryFn: () => api<ScannedFile[]>(`/bids/${id}/scanned`), refetchInterval: (q) => (q.state.data?.some((f) => f.waiting) ? 3000 : false) });

/** Loads the whole bid again when a reading ends, by AI or by OCR, whichever tab is open. */
export function useFinishedReads(id: string) {
  const client = useQueryClient();
  const reads = useReads(id);
  const scanned = useScanned(id);
  const waiting = (reads.data?.items.filter(busy).length ?? 0) + (scanned.data?.filter((f) => f.waiting).length ?? 0);
  const before = useRef(0);
  useEffect(() => {
    if (waiting < before.current) client.invalidateQueries();
    before.current = waiting;
  }, [client, waiting]);
}

function ReadStatus({ read, wait }: { read: Read; wait: Wait | null }) {
  if (read.status === "failed") return <p role="alert" className="text-red-800">Not read by AI: {read.error}</p>;
  if (read.status === "running") return <p role="status" className="text-sky-900">Claude is reading this PDF. This usually takes under a minute; a long one takes longer.</p>;
  if (read.status === "queued") {
    const why = wait ? `${wait.why} ${wait.then}` : read.error;
    return <p role="status" className={why ? "text-amber-800" : "text-sky-900"}>Waiting for AI. {why ?? "It starts by itself in a moment."}</p>;
  }
  return (
    <p className="text-green-800">
      Read by AI {formatDateTime(read.finished_at)} · {read.pages} {read.pages === 1 ? "page" : "pages"}{read.cost_usd !== null && ` · cost ${formatDollars(read.cost_usd)}`}. What was found is on this page and under Papers.
    </p>
  );
}

/** What OCR read from the scanned pages of one file. */
function ScannedPages({ file: f, wait, onOpen }: { file: ScannedFile; wait: Wait | null; onOpen: (page: number) => void }) {
  if (f.waiting && wait?.cause === "computer") return <p role="status" className="text-amber-800">The scanned pages wait for OCR. {wait.why} {wait.then}</p>;
  if (f.waiting) return <p role="status" className="text-sky-900">Reading the scanned pages by OCR. This takes a few seconds for each page.</p>;
  if (f.problem) return <p className="text-amber-800">{f.problem}</p>;
  return (
    <details className="group">
      <summary className="cursor-pointer text-amber-800">{f.pages.length} scanned {f.pages.length === 1 ? "page" : "pages"} read by OCR. Please check: OCR can misread words and numbers. <span className="font-medium text-primary underline group-open:hidden">Show the text</span></summary>
      <ul className="mt-2 space-y-3">
        {f.pages.map((p) => (
          <li key={p.page} className="overflow-hidden rounded-lg border">
            <p className="flex flex-wrap items-center gap-x-3 border-b bg-muted/40 px-3 py-1.5 text-xs"><button type="button" className="font-medium text-primary underline" onClick={() => onOpen(p.page)}>Page {p.page}</button>{!p.clear && <span className="font-medium text-amber-800">Hard to read. Look at the page itself.</span>}</p>
            <p className="max-h-80 overflow-y-auto px-3 py-2 text-xs leading-5 break-words whitespace-pre-wrap">{p.text || "No words were found on this page."}</p>
          </li>
        ))}
      </ul>
    </details>
  );
}

function useAddPdf(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (files: File[]) => upload<{ scan: ScanResult }>(`/bids/${id}/documents`, files),
    onSuccess: ({ scan }) => {
      client.invalidateQueries();
      if ("pages" in scan) toast.success("PDF added and read in full."); else toast.info(`PDF added. ${scan.problem}`);
    },
  });
}

/** The button of the next step, when that is the bid's PDF. */
export function AddPdf({ id, label }: { id: string; label: string }) {
  const add = useAddPdf(id);
  return <><FileButton label={label} name="The bid PDF" accept=".pdf" size="lg" variant="default" pending={add.isPending} onPick={(files) => add.mutate(files)} />{add.isError && <div className="basis-full"><ErrorState error={add.error} /></div>}</>;
}

export function BidPdfs({ bid }: { bid: BidDetail }) {
  const id = String(bid.id);
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const reads = useReads(id);
  const open = useOpenFile();
  const add = useAddPdf(id);
  const scanned = useScanned(id).data ?? [];
  const read = useMutation({
    mutationFn: (fileId: number) => api(`/bids/${id}/documents/${fileId}/read`, { method: "POST" }),
    onSettled: () => client.invalidateQueries({ queryKey: ["reads", id] }),
    onError: (e) => toast.error(errorText(e)),
  });
  if (reads.isPending) return <Loading rows={3} />;
  if (reads.isError) return <ErrorState error={reads.error} retry={reads.refetch} />;
  const { items, scans, available, is_mock, ai_mode, left_today, wait } = reads.data;
  return (
    <Section id="part-pdf" title="Bid PDF" count={bid.documents.length}>
      {can && (
        <div className="flex flex-wrap items-center gap-3 border-b px-5 py-3.5">
          <FileButton label="Add PDF" name="Add a PDF to this bid" accept=".pdf" variant="default" pending={add.isPending} onPick={(files) => add.mutate(files)} />
          <p className="flex-1 basis-72 text-xs text-muted-foreground">
            A bid PDF from GeM is read in full as soon as you add it, at no cost. Scanned pages are read by OCR on our own computer, and you check them.{" "}
            {!available ? "The AI reader, for special conditions, is not set up."
              : is_mock ? "Test reader: it only understands invented test PDFs and costs nothing."
              : ai_mode ? "AI mode is on: when you accept a bid, AI also reads its PDFs by itself, for special conditions and papers that are easy to miss."
              : `"Read with AI" is for the buyer's separate files, special conditions and scans that OCR cannot read. It sends that PDF to Claude (Anthropic) and costs about $0.20 for a short bid, more for a long one. ${left_today} readings left today.`}
          </p>
        </div>
      )}
      {add.isError && <div className="border-b p-5"><ErrorState error={add.error} /></div>}
      {bid.documents.length === 0 ? <Empty inside>No bid PDF yet. Download the bid PDF from GeM and add it here.</Empty> : (
        <ul className="divide-y">
          {bid.documents.map((d) => {
            const last = items.find((r) => r.file_id === d.file_id);
            const scan = scans[d.file_id];
            const pictures = scanned.find((f) => f.file_id === d.file_id);
            return (
              <li key={d.file_id} className="space-y-1 px-5 py-3.5">
                <div className="flex flex-wrap items-center gap-3">
                  <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><FileText className="size-4.5" /></span>
                  <span className="min-w-0 flex-1 basis-60">
                    <span className="block truncate font-medium">{d.filename}</span>
                    <span className="text-xs text-muted-foreground" title={`SHA-256: ${d.sha256}`}>
                      {formatSize(d.size_bytes)} · uploaded {formatDateTime(d.created_at)} · {d.removed_at ? "read, then removed" : `original kept, fingerprint ${d.sha256.slice(0, 12)}`}
                    </span>
                  </span>
                  {!d.removed_at && <Button size="sm" variant="outline" disabled={open.isPending} onClick={() => open.mutate({ path: `/bids/${id}/documents/${d.file_id}/link` })}>Open</Button>}
                  {can && available && !d.removed_at && <Button size="sm" variant={last || scan ? "outline" : "default"} disabled={read.isPending || (!!last && busy(last))} onClick={() => read.mutate(d.file_id)}>{last?.status === "succeeded" ? "Read again" : "Read with AI"}</Button>}
                </div>
                {scan && <p className="text-green-800">Read in full {formatDateTime(scan.at)} · {scanSummary(scan)}.</p>}
                {scan?.warnings.map((w) => <p key={w} className="text-amber-800">{w}</p>)}
                {pictures && <ScannedPages file={pictures} wait={wait} onOpen={(page) => open.mutate({ path: `/bids/${id}/documents/${d.file_id}/link`, page })} />}
                {last && <ReadStatus read={last} wait={wait} />}
                {d.removed_at && <p className="text-xs text-muted-foreground">The app removed this PDF after reading it, and kept everything it read. To open it here or read it with AI, add the PDF again. Then it stays.</p>}
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}
