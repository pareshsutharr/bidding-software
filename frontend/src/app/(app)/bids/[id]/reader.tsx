"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useEffect, useRef } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading } from "@/components/common";
import { FileButton, useOpenFile } from "@/components/files";
import { useCan } from "@/components/shell";
import { scanSummary } from "@/components/upload-files";
import { Button } from "@/components/ui/button";
import { api, errorText, upload } from "@/lib/api";
import { formatDateTime, formatDollars, formatSize } from "@/lib/format";
import type { BidDetail, Read, Reads, ScanResult } from "@/lib/types";

const busy = (r: Read) => r.status === "queued" || r.status === "running";

const useReads = (id: string) =>
  useQuery({ queryKey: ["reads", id], queryFn: () => api<Reads>(`/bids/${id}/reads`), refetchInterval: (q) => (q.state.data?.items.some(busy) ? 2000 : false) });

/** Loads the whole tender again when a reading ends, whichever tab is open. */
export function useFinishedReads(id: string) {
  const client = useQueryClient();
  const reads = useReads(id);
  const waiting = reads.data?.items.filter(busy).length ?? 0;
  const before = useRef(0);
  useEffect(() => {
    if (waiting < before.current) client.invalidateQueries();
    before.current = waiting;
  }, [client, waiting]);
}

function ReadStatus({ read }: { read: Read }) {
  if (read.status === "failed") return <p role="alert" className="text-red-800">Not read: {read.error}</p>;
  if (busy(read)) return <p role="status" className="text-sky-900">{read.error ?? (read.status === "queued" ? "Waiting to be read…" : "Claude is reading this PDF. This usually takes under a minute; a long one takes longer.")}</p>;
  return (
    <p className="text-green-800">
      Read by AI {formatDateTime(read.finished_at)} · {read.pages} {read.pages === 1 ? "page" : "pages"}{read.cost_usd !== null && ` · cost ${formatDollars(read.cost_usd)}`}. See Details and Requirements for what was found.
    </p>
  );
}

export function DocumentsTab({ bid }: { bid: BidDetail }) {
  const id = String(bid.id);
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const reads = useReads(id);
  const open = useOpenFile();
  const add = useMutation({
    mutationFn: (files: File[]) => upload<{ scan: ScanResult }>(`/bids/${id}/documents`, files),
    onSuccess: ({ scan }) => {
      client.invalidateQueries();
      if ("pages" in scan) toast.success("PDF added and read in full."); else toast.info(`PDF added. ${scan.problem}`);
    },
  });
  const read = useMutation({
    mutationFn: (fileId: number) => api(`/bids/${id}/documents/${fileId}/read`, { method: "POST" }),
    onSettled: () => client.invalidateQueries({ queryKey: ["reads", id] }),
    onError: (e) => toast.error(errorText(e)),
  });
  if (reads.isPending) return <Loading rows={3} />;
  if (reads.isError) return <ErrorState error={reads.error} retry={reads.refetch} />;
  const { items, scans, available, is_mock, left_today } = reads.data;
  return (
    <div className="space-y-4">
      {can && (
        <div className="flex flex-wrap items-center gap-3">
          <FileButton label="Add PDF" name="Add a PDF to this tender" accept=".pdf" variant="default" pending={add.isPending} onPick={(files) => add.mutate(files)} />
          <p className="flex-1 basis-72 text-xs text-muted-foreground">
            A bid PDF from GeM is read in full as soon as you add it, at no cost.{" "}
            {!available ? "The AI reader, for scans and special conditions, is not set up."
              : is_mock ? "Test reader: it only understands invented test PDFs and costs nothing."
              : `"Read with AI" is for scans, the buyer's separate files and special conditions. It sends that PDF to Claude (Anthropic) and costs about $0.10 for a short bid, more for a long one. ${left_today} readings left today.`}
          </p>
        </div>
      )}
      {add.isError && <ErrorState error={add.error} />}
      {bid.documents.length === 0 ? <Empty>No bid document yet. Download the bid PDF from GeM and add it here.</Empty> : (
        <ul className="panel divide-y overflow-hidden">
          {bid.documents.map((d) => {
            const last = items.find((r) => r.file_id === d.file_id);
            const scan = scans[d.file_id];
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
                  {can && available && !d.removed_at && <Button size="sm" variant={last || scan ? "outline" : "default"} disabled={read.isPending || (!!last && busy(last)) || left_today === 0} onClick={() => read.mutate(d.file_id)}>{last?.status === "succeeded" ? "Read again" : "Read with AI"}</Button>}
                </div>
                {scan && <p className="text-green-800">Read in full {formatDateTime(scan.at)} · {scanSummary(scan)}. See Details and Requirements.</p>}
                {scan?.warnings.map((w) => <p key={w} className="text-amber-800">{w}</p>)}
                {last && <ReadStatus read={last} />}
                {d.removed_at && <p className="text-xs text-muted-foreground">The app keeps what it read, not the PDF. To open it here or read it with AI, add the PDF again. Then it stays.</p>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
