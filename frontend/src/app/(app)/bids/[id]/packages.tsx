"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { toast } from "sonner";
import { ErrorState, Loading, Section } from "@/components/common";
import { useOpenFile } from "@/components/files";
import { useCan } from "@/components/me";
import { PackageState } from "@/components/package-state";
import { Button, buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatDateTime, formatSize } from "@/lib/format";
import type { BidPackages, Package } from "@/lib/types";

/** The PDFs to upload on GeM. The app joins the papers by itself when the last one is settled. */
export function Packages({ id }: { id: string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const packages = useQuery({ queryKey: ["packages", id], queryFn: () => api<BidPackages>(`/bids/${id}/packages`) });
  const make = useMutation({
    mutationFn: () => api<BidPackages>(`/bids/${id}/packages`, { method: "POST" }),
    onSuccess: (data) => { client.invalidateQueries(); toast.success(`Version ${data.items[0].version_no} is ready.`); },
  });
  if (packages.isPending) return <Loading rows={2} />;
  if (packages.isError) return <ErrorState error={packages.error} retry={packages.refetch} />;
  const p = packages.data;
  const [latest, ...earlier] = p.items;
  const settled = p.required > 0 && p.open.length === 0;
  const again = !!latest?.current && !p.ready; // sent back or changed: the same papers must be confirmed once more
  return (
    <Section
      id="part-package"
      title="The finished PDFs"
      label="Submission package"
      description="One PDF for each section on GeM. The app makes them by itself when every paper is ready."
      action={latest && <a href={`/api/packages/${latest.id}/zip`} download className={buttonVariants({ size: "sm", variant: "outline" })}><Download aria-hidden />Download all (ZIP)</a>}
    >
      {latest ? <Files of={latest} /> : <p className="px-5 py-4 text-muted-foreground">{settled ? "They are being made now." : `Not yet: ${p.open.length} ${p.open.length === 1 ? "paper is" : "papers are"} still open.`}</p>}
      {can && settled && !(latest?.current && p.ready) && (
        <div className="flex flex-wrap items-center gap-3 border-t px-5 py-3.5">
          <Button variant="outline" disabled={make.isPending} onClick={() => make.mutate()}>{make.isPending ? "One moment…" : again ? `Yes, version ${latest.version_no} is still right` : "Make them now"}</Button>
          {again && <span className="text-amber-800">The bid was sent back or its terms changed. Look at the PDFs, then confirm them.</span>}
        </div>
      )}
      {make.isError && <div className="border-t p-5"><ErrorState error={make.error} /></div>}
      {earlier.length > 0 && (
        <details className="border-t">
          <summary className="cursor-pointer px-5 py-3.5 text-muted-foreground hover:bg-muted/40">Earlier versions ({earlier.length})</summary>
          {earlier.map((v) => <div key={v.id} className="border-t"><Files of={v} /></div>)}
        </details>
      )}
    </Section>
  );
}

function Files({ of: v }: { of: Package }) {
  const open = useOpenFile();
  return (
    <>
      <p className="flex flex-wrap items-center gap-2 px-5 py-3.5"><b>Version {v.version_no}</b> <PackageState current={v.current} /> <span className="text-xs text-muted-foreground">{v.document_count} {v.document_count === 1 ? "paper" : "papers"}, {v.pages} {v.pages === 1 ? "page" : "pages"} · {v.created_by}, {formatDateTime(v.created_at)}</span></p>
      <ul className="divide-y border-t">
        {v.sections.map((s) => (
          <li key={s.file_id} className="flex flex-wrap items-center gap-3 px-5 py-3">
            <div className="min-w-0 flex-1 basis-60">
              <p className="font-medium break-words">{s.filename}</p>
              <p className="text-xs text-muted-foreground">{s.pages} {s.pages === 1 ? "page" : "pages"} · {formatSize(s.size_bytes)} · {s.documents.map((d) => `${d.title} (v${d.version_no})`).join(", ")}</p>
            </div>
            <Button size="sm" variant="outline" aria-label={`Open ${s.filename}`} onClick={() => open.mutate({ path: `/packages/${v.id}/files/${s.file_id}/link` })}>Open</Button>
          </li>
        ))}
      </ul>
    </>
  );
}
