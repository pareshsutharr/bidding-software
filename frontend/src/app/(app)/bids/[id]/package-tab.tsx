"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, FactGrid } from "@/components/common";
import { useOpenFile } from "@/components/files";
import { PackageState } from "@/components/package-state";
import { useCan } from "@/components/shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatDateTime, formatSize } from "@/lib/format";
import type { BidPackages } from "@/lib/types";
import { useRequirements } from "./requirements-tab";
import { cn } from "@/lib/utils";

export function PackageTab({ id }: { id: string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const packages = useQuery({ queryKey: ["packages", id], queryFn: () => api<BidPackages>(`/bids/${id}/packages`) });
  const list = useRequirements(id);
  const open = useOpenFile();
  const make = useMutation({
    mutationFn: () => api<BidPackages>(`/bids/${id}/packages`, { method: "POST" }),
    onSuccess: (data) => { client.invalidateQueries(); toast.success(`Version ${data.items[0].version_no} is ready.`); },
  });
  if (packages.isPending || list.isPending) return <Loading />;
  if (packages.isError) return <ErrorState error={packages.error} retry={packages.refetch} />;
  if (list.isError) return <ErrorState error={list.error} retry={list.refetch} />;
  const p = packages.data;
  const count = (...statuses: string[]) => list.data.filter((r) => statuses.includes(r.status)).length;
  const current = !!p.items[0]?.current;
  const again = current && !p.ready; // sent back or changed: the same papers must be confirmed once more
  const upToDate = current && p.ready;
  return (
    <div className="space-y-4">
      <FactGrid className="grid-cols-2 sm:grid-cols-5" facts={([["Asked for", p.required], ["Available", count("available")], ["Missing or expired", count("missing", "expired")], ["Waiting for confirmation", count("confirm")], ["Not needed", count("not_needed")]] as const).map(([label, n]) => [label, <span key={label} className="text-xl font-semibold tabular-nums">{n}</span>])} />
      {p.open.length > 0 && <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900"><p className="font-medium">Settle these on the Requirements tab first:</p><ul className="list-disc pl-5">{p.open.map((name, i) => <li key={i}>{name}</li>)}</ul></div>}
      {can && (
        <div className="flex flex-wrap items-center gap-3">
          <Button disabled={make.isPending || p.required === 0 || p.open.length > 0 || upToDate} onClick={() => make.mutate()}>{make.isPending ? "Working…" : again ? `Confirm version ${p.items[0].version_no} again` : p.items.length ? "Make a new version" : "Make the package"}</Button>
          {again && <span className="text-amber-800">The bid was sent back or its terms changed. Check the PDFs, then confirm them again.</span>}
          {upToDate && <span className="text-muted-foreground">Nothing has changed since version {p.items[0].version_no}.</span>}
        </div>
      )}
      {make.isError && <ErrorState error={make.error} />}
      <p className="text-xs text-muted-foreground">The package holds only documents someone confirmed. Check each PDF, then upload them on GeM yourself.</p>
      {p.items.length === 0 ? <Empty>No package yet.</Empty> : p.items.map((v, i) => (
        <details key={v.id} open={i === 0} className="panel overflow-hidden">
          <summary className="cursor-pointer px-5 py-3.5 hover:bg-muted/40"><b>Version {v.version_no}</b> <PackageState current={v.current} /> <span className="text-xs text-muted-foreground">{v.document_count} documents, {v.pages} pages · {v.created_by}, {formatDateTime(v.created_at)}</span></summary>
          <ul className="divide-y border-t">
            {v.sections.map((s) => (
              <li key={s.file_id} className="flex flex-wrap items-center gap-3 px-5 py-3.5">
                <div className="min-w-0 flex-1 basis-60">
                  <p className="font-medium">{s.filename}</p>
                  <p className="text-xs text-muted-foreground">{s.pages} {s.pages === 1 ? "page" : "pages"} · {formatSize(s.size_bytes)} · {s.documents.map((d) => `${d.title} (v${d.version_no})`).join(", ")}</p>
                </div>
                <Button size="sm" variant="outline" aria-label={`Open ${s.filename}`} onClick={() => open.mutate({ path: `/packages/${v.id}/files/${s.file_id}/link` })}>Open</Button>
              </li>
            ))}
          </ul>
          <div className="border-t px-5 py-3.5"><a href={`/api/packages/${v.id}/zip`} download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}>Download all (ZIP)</a></div>
        </details>
      ))}
    </div>
  );
}
