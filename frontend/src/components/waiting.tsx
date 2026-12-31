"use client";

import { useQuery } from "@tanstack/react-query";
import { CirclePause } from "lucide-react";
import Link from "next/link";
import { useCan } from "@/components/me";
import { buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { Intake } from "@/lib/types";

export const useIntake = () => useQuery({ queryKey: ["intake"], queryFn: () => api<Intake>("/intake"), refetchInterval: 60_000 });

/** Documents that have to wait, why, and how they go on by themselves. Nothing while all is well. */
export function WaitingDocuments() {
  const admin = useCan()("manage_settings");
  const { wait, waiting = 0 } = useIntake().data ?? {};
  if (!wait || waiting === 0) return null;
  return (
    <section aria-label="Waiting documents" className="panel mb-6 flex flex-wrap items-center gap-x-5 gap-y-3 p-4">
      <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-xl bg-amber-50 text-amber-700"><CirclePause className="size-5" /></span>
      <div role="status" className="min-w-0 flex-1 basis-64 space-y-1">
        <p className="font-medium">{formatNumber(waiting)} {waiting === 1 ? "document is" : "documents are"} waiting to be read</p>
        <p className="text-amber-800">{wait.why}</p>
        <p className="text-xs text-muted-foreground">{wait.then}</p>
      </div>
      {admin && wait.cause !== "computer" && <Link href="/settings?tab=reader" className={buttonVariants({ variant: "outline" })}>AI mode</Link>}
    </section>
  );
}

/** For a window in which something was started that only the worker can do. */
export function ComputerOff() {
  const { wait } = useIntake().data ?? {};
  if (wait?.cause !== "computer") return null;
  return <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">{wait.why} {wait.then}</p>;
}
