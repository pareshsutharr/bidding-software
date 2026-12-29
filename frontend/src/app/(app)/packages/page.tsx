"use client";

import { useQuery } from "@tanstack/react-query";
import { Download, Package } from "lucide-react";
import Link from "next/link";
import { Deadline, Empty, ErrorState, Loading, MockBadge, PageHeader } from "@/components/common";
import { PackageState } from "@/components/package-state";
import { buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { PackageRow } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function PackagesPage() {
  const packages = useQuery({ queryKey: ["packages"], queryFn: () => api<PackageRow[]>("/packages") });
  return (
    <>
      <PageHeader title="Submission Packages" description="The latest package of each tender: one PDF for each section, ready for you to upload on GeM yourself." />
      {packages.isPending ? <Loading /> : packages.isError ? <ErrorState error={packages.error} retry={packages.refetch} /> : packages.data.length === 0 ? (
        <Empty icon={Package} href="/requirements" action="Open Document Requirements">No package has been made yet. Settle a tender&apos;s documents, then make it on the tender&apos;s Submission Package tab.</Empty>
      ) : (
        <ul className="panel divide-y overflow-hidden">
          {packages.data.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-x-5 gap-y-3 px-5 py-4 transition-colors hover:bg-muted/40">
              <div className="min-w-0 flex-1 basis-72">
                <Link href={`/bids/${p.bid_id}?tab=package`} className="font-medium hover:text-primary hover:underline">{p.title ?? "Item not known"}</Link>
                <p className="text-xs text-muted-foreground">{p.bid_number} {p.is_mock && <MockBadge />} · version {p.version_no} · {p.sections.length} PDFs, {p.pages} pages · {p.created_by}, {formatDateTime(p.created_at)}</p>
              </div>
              <PackageState current={p.current} />
              <Deadline at={p.closes_at} />
              <a href={`/api/packages/${p.id}/zip`} download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><Download /> Download all (ZIP)</a>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
