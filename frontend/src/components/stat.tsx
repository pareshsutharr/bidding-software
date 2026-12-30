import { ArrowUpRight, type LucideIcon } from "lucide-react";
import Link from "next/link";
import type { Tone } from "@/components/common";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

const TILES: Record<Tone, string> = {
  slate: "bg-slate-100 text-slate-600",
  indigo: "bg-indigo-50 text-indigo-600",
  sky: "bg-sky-50 text-sky-700",
  green: "bg-green-50 text-green-700",
  amber: "bg-amber-50 text-amber-700",
  red: "bg-red-50 text-red-600 dark:text-red-400",
};

export type StatProps = { label: string; value: number; icon: LucideIcon; tone?: Tone; note?: string; href?: string };

/** One number of a summary. It is a link when there is a list behind it. */
export function Stat({ label, value, icon: Icon, tone = "slate", note, href }: StatProps) {
  const inside = (
    <>
      <span className="flex items-start justify-between gap-2">
        <span className="text-xs leading-4 text-muted-foreground">{label}</span>
        <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-lg", TILES[tone])}><Icon className="size-4" /></span>
      </span>
      <span className="mt-1 block text-2xl font-semibold tracking-tight">{formatNumber(value)}</span>
      <span className="mt-0.5 flex min-h-4 items-end justify-between gap-2 text-xs text-muted-foreground">
        {note}
        {href && <ArrowUpRight aria-hidden className="ml-auto size-3.5 shrink-0 text-slate-400 transition-colors group-hover:text-primary" />}
      </span>
    </>
  );
  const box = "flex h-full flex-col p-4";
  return (
    <li className="panel min-w-0">
      {href ? <Link href={href} className={cn(box, "group rounded-[inherit] transition-shadow outline-none hover:shadow-md focus-visible:ring-3 focus-visible:ring-ring/50")}>{inside}</Link> : <div className={box}>{inside}</div>}
    </li>
  );
}
