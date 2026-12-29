import { Chip } from "@/components/common";
import { cn } from "@/lib/utils";

const TONES: Record<string, string> = {
  high: "border-green-200 bg-green-50 text-green-800",
  medium: "border-amber-200 bg-amber-50 text-amber-800",
  low: "border-slate-200 bg-slate-50 text-slate-700",
};

export function ScoreBadge({ total, level }: { total: number | null; level: string | null }) {
  if (total === null || level === null) return <span className="text-xs text-muted-foreground italic">Not scored yet</span>;
  return (
    <span className={cn("inline-block rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap capitalize", TONES[level])}>
      {total}/100 · {level}
    </span>
  );
}

/** Explains why a tender stands above others with more points. */
export function OursBadge({ show }: { show: boolean }) {
  return show ? <Chip tone="green">Only our products</Chip> : null;
}

export function MatchReasons({ reasons }: { reasons: string[] }) {
  if (reasons.length === 0) return <span className="text-xs text-muted-foreground">No keyword matched</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {reasons.map((r) => <span key={r} className="rounded-md bg-accent px-2 py-0.5 text-xs text-accent-foreground">{r}</span>)}
    </span>
  );
}

const RING: Record<string, string> = { high: "text-green-600", medium: "text-amber-500", low: "text-slate-400" };

/** The score as a ring that fills up to 100. The number is always written inside. */
export function ScoreRing({ total, level }: { total: number | null; level: string | null }) {
  if (total === null || level === null) return <span title="Not scored yet" className="grid size-11 shrink-0 place-items-center rounded-full border-3 border-dashed text-xs text-muted-foreground">–</span>;
  return (
    <span className="relative grid size-11 shrink-0 place-items-center text-sm font-semibold tabular-nums">
      <svg aria-hidden viewBox="0 0 44 44" className={cn("absolute inset-0 -rotate-90", RING[level])}>
        <circle cx="22" cy="22" r="19" fill="none" strokeWidth="4" className="stroke-slate-200" />
        {total > 0 && <circle cx="22" cy="22" r="19" fill="none" strokeWidth="4" stroke="currentColor" strokeLinecap="round" pathLength="100" strokeDasharray={`${Math.min(total, 100)} 100`} />}
      </svg>
      {total}
    </span>
  );
}
