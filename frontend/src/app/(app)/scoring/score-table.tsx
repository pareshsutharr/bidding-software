"use client";

import { useQuery } from "@tanstack/react-query";
import { Chip, Empty, ErrorState, Loading } from "@/components/common";
import { ScoreBadge } from "@/components/score";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { BidScore } from "@/lib/types";

const RESULT = { yes: ["Yes", "green"], partly: ["Partly", "sky"], no: ["No", "red"], unknown: ["Needs info", "amber"] } as const;

export function ScoreTable({ id }: { id: number | string }) {
  const score = useQuery({ queryKey: ["score", String(id)], queryFn: () => api<BidScore | null>(`/bids/${id}/score`) });
  if (score.isPending) return <Loading rows={4} />;
  if (score.isError) return <ErrorState error={score.error} retry={score.refetch} />;
  if (!score.data) return <Empty>This tender has not been scored yet. Scores are updated within a minute.</Empty>;
  const s = score.data;
  return (
    <div className="space-y-3">
      <p className="flex flex-wrap items-center gap-2"><ScoreBadge total={s.total} level={s.level} /><span className="text-xs text-muted-foreground">Scored {formatDateTime(s.computed_at)}</span></p>
      <div className="panel overflow-x-auto">
        <table className="w-full min-w-[560px] text-left">
          <thead className="table-head"><tr><th className="px-4 py-3">Rule</th><th className="px-4 py-3">Met?</th><th className="px-4 py-3">Why</th><th className="px-4 py-3 text-right">Points</th></tr></thead>
          <tbody className="divide-y">
            {s.lines.map((l) => <tr key={l.key}><td className="px-4 py-3 font-medium">{l.name}</td><td className="px-4 py-3"><Chip dot tone={RESULT[l.result][1]}>{RESULT[l.result][0]}</Chip></td><td className="px-4 py-3 text-muted-foreground">{l.note}</td><td className="px-4 py-3 text-right tabular-nums">{l.points} of {l.weight}</td></tr>)}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">“Needs info” means a value is missing. It gives no points, but it is not a failed check.</p>
    </div>
  );
}
