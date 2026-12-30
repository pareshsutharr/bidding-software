"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, CircleHelp, Minus, X } from "lucide-react";
import { Empty, ErrorState, Loading } from "@/components/common";
import { api } from "@/lib/api";
import type { BidScore } from "@/lib/types";

const RESULT = { yes: [Check, "Yes", "text-green-700"], partly: [Minus, "Partly", "text-sky-700"], no: [X, "No", "text-red-700"], unknown: [CircleHelp, "Needs info", "text-amber-700"] } as const;

/** Why a bid got its score, one line for each rule. */
export function ScoreLines({ id }: { id: number | string }) {
  const score = useQuery({ queryKey: ["score", String(id)], queryFn: () => api<BidScore | null>(`/bids/${id}/score`) });
  if (score.isPending) return <Loading rows={4} />;
  if (score.isError) return <ErrorState error={score.error} retry={score.refetch} />;
  if (!score.data) return <Empty inside>This bid has no score yet. Scores come within a minute.</Empty>;
  return (
    <ul className="divide-y">
      {score.data.lines.map((l) => {
        const [Icon, said, tone] = RESULT[l.result];
        return (
          <li key={l.key} className="flex gap-3 px-5 py-3">
            <Icon aria-label={said} className={`mt-0.5 size-4 shrink-0 ${tone}`} />
            <span className="min-w-0 flex-1"><span className="flex justify-between gap-2 font-medium">{l.name}<span className="font-normal whitespace-nowrap text-muted-foreground tabular-nums">{l.points} of {l.weight}</span></span><span className="block text-xs break-words text-muted-foreground">{l.note}</span></span>
          </li>
        );
      })}
    </ul>
  );
}
