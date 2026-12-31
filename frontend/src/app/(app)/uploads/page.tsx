"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, PageHeader, Section, Toggle } from "@/components/common";
import { nextLook, UploadBox, UploadRow } from "@/components/upload-files";
import { useIntake, WaitingDocuments } from "@/components/waiting";
import { api, errorText } from "@/lib/api";
import type { GemDownloads, Upload, Wait } from "@/lib/types";

export default function UploadsPage() {
  const [read, setRead] = useState(false);
  const intake = useIntake().data;
  const left = intake?.readings_left;
  const canRead = !!intake && left !== null && !intake.ai_mode;
  const uploads = useQuery({
    queryKey: ["uploads"],
    queryFn: () => api<{ items: Upload[]; total: number; wait: Wait | null }>("/uploads"),
    refetchInterval: (q) => nextLook(q.state.data?.items ?? [], q.state.data?.wait ?? null),
  });
  return (
    <>
      <PageHeader title="Upload files" description="Bid PDFs from GeM, or a list of bids in CSV or Excel." />
      <WaitingDocuments />
      <div className="mb-5 space-y-3">
        <UploadBox title="Drop bid PDFs here, or one CSV or Excel list of bids." accept=".pdf,.csv,.xlsx" label="Choose bid files" read={read && canRead}>
          <p className="max-w-2xl text-xs text-balance text-muted-foreground">
            A PDF is filed under the bid number found in it, and the app reads all of it. Scanned pages are read by OCR, and you check them. For lists, start from the <a className="font-medium text-primary hover:underline" href="/api/uploads/template.csv">CSV template</a>. Dates are day first, in IST.
          </p>
        </UploadBox>
        {intake?.ai_mode ? <p><strong className="font-semibold">AI mode is on.</strong> Whatever the app cannot read itself, AI reads without being asked.</p> : (
        <label className="flex items-start gap-2.5">
          <input type="checkbox" className="mt-0.5" checked={read && canRead} disabled={!canRead} onChange={(e) => setRead(e.target.checked)} />
          <span>
            Also read each PDF with AI
            <span className="block text-xs text-muted-foreground">
              {left === null ? "The AI reader is not set up. You do not need it for a normal bid PDF."
                : "Only needed to look for special conditions in the terms, or for a scan that OCR cannot read. A short bid costs about $0.20."}
            </span>
          </span>
        </label>
        )}
        <DownloadsFolder />
      </div>
      {uploads.isPending ? <Loading /> : uploads.isError ? <ErrorState error={uploads.error} retry={uploads.refetch} /> : uploads.data.items.length === 0 ? (
        <Empty>Nothing has been uploaded yet.</Empty>
      ) : (
        <Section title="Recent uploads" count={uploads.data.total}>
          <ul className="divide-y" aria-label="Recent uploads">{uploads.data.items.map((item) => <UploadRow key={item.id} item={item} wait={uploads.data.wait} />)}</ul>
        </Section>
      )}
    </>
  );
}

/** Only where the Downloads folder of this computer is connected to the app. */
function DownloadsFolder() {
  const client = useQueryClient();
  const state = useQuery({
    queryKey: ["gem-downloads"],
    queryFn: () => api<GemDownloads>("/gem-downloads"),
    refetchInterval: (q) => (q.state.data?.enabled ? 10_000 : false),
  }).data;
  const change = useMutation({
    mutationFn: (enabled: boolean) => api<GemDownloads>("/gem-downloads", { method: "PUT", body: { enabled } }),
    onSuccess: (data) => client.setQueryData(["gem-downloads"], data),
    onError: (e) => toast.error(errorText(e)),
  });
  if (!state?.connected) return null;
  return (
    <div className="flex items-start gap-3">
      <Toggle on={state.enabled} disabled={change.isPending} aria-label="Watch the Downloads folder" onClick={() => change.mutate(!state.enabled)} />
      <div>
        <p>Also take bid PDFs from the Downloads folder of this computer</p>
        <p className="text-xs text-muted-foreground">It opens only files named GeM-Bidding-….pdf and leaves them where they are.{state.enabled && state.by && ` They come in under the name of ${state.by}.`}</p>
        {state.problem && <p role="alert" className="text-xs wrap-anywhere text-amber-800">{state.problem}</p>}
      </div>
    </div>
  );
}
