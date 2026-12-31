import { ArrowRightLeft, BookOpen, Check, Download, FileCheck2, FileText, History, IndianRupee, KeyRound, ListChecks, type LucideIcon, MessageSquare, Package, PencilLine, Send, Sparkles, Tags, Trophy, UserRound, X } from "lucide-react";
import Link from "next/link";
import type { Tone } from "@/components/common";
import { describeEvent } from "@/lib/events";
import { formatDateTime } from "@/lib/format";
import type { AuditEvent } from "@/lib/types";
import { cn } from "@/lib/utils";

const RINGS: Record<Tone, string> = {
  slate: "bg-slate-100 text-slate-600",
  indigo: "bg-indigo-50 text-indigo-600",
  sky: "bg-sky-50 text-sky-700",
  green: "bg-green-50 text-green-700",
  amber: "bg-amber-50 text-amber-700",
  red: "bg-red-50 text-red-600 dark:text-red-400",
};
// The first start that fits decides the picture.
const LOOKS: [string, LucideIcon, Tone][] = [
  ["bid.package", Package, "indigo"],
  ["bid.document_read", Sparkles, "indigo"],
  ["bid.document", FileText, "sky"],
  ["bid.assigned", UserRound, "slate"],
  ["bid.changed", PencilLine, "slate"],
  ["bid.fact", PencilLine, "slate"],
  ["bid.catalogue", BookOpen, "green"],
  ["bid.letter", FileText, "sky"],
  ["bid.taken_over", Download, "indigo"],
  ["requirement.", ListChecks, "indigo"],
  ["document.", FileCheck2, "green"],
  ["submission.", Send, "green"],
  ["result.", Trophy, "amber"],
  ["clarification.", MessageSquare, "amber"],
  ["rate.", IndianRupee, "amber"],
  ["cost.", IndianRupee, "slate"],
  ["catalogue.", BookOpen, "sky"],
  ["line.", BookOpen, "sky"],
  ["past_price.", IndianRupee, "sky"],
  ["keyword.", Tags, "indigo"],
  ["scoring.", Tags, "indigo"],
  ["tender_iq.", Download, "indigo"],
  ["gem.", Download, "indigo"],
  ["ai_mode.", Sparkles, "indigo"],
  ["user.", KeyRound, "slate"],
];
const BAD = ["FILTERED_OUT", "REJECTED", "MISSED", "LOST", "DISQUALIFIED", "CANCELLED"];
const GOOD = ["SHORTLISTED", "READY_TO_SUBMIT", "SUBMITTED", "WON"];

function look({ action, details }: AuditEvent): [LucideIcon, Tone] {
  const found = LOOKS.find(([start]) => action.startsWith(start));
  if (found) return [found[1], found[2]];
  if (typeof details.to === "string") return BAD.includes(details.to) ? [X, "red"] : GOOD.includes(details.to) ? [Check, "green"] : [ArrowRightLeft, "slate"];
  return [History, "slate"];
}

type Event = AuditEvent & { id?: number; bid_id?: number | null; bid_number?: string | null };

/** What happened, newest first, joined by a line. */
export function Timeline({ events, className }: { events: Event[]; className?: string }) {
  return (
    <ol className={className}>
      {events.map((e, i) => {
        const [Icon, tone] = look(e);
        return (
          <li key={e.id ?? events.length - i} className="group relative flex gap-3 pb-5 last:pb-0">
            <span aria-hidden className="absolute top-8 bottom-0 left-3.5 w-px bg-border group-last:hidden" />
            <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-full", RINGS[tone])}><Icon className="size-3.5" /></span>
            <div className="min-w-0 pt-0.5">
              <p className="break-words">{describeEvent(e)}</p>
              {e.reason && <p className="text-muted-foreground">“{e.reason}”</p>}
              <p className="mt-0.5 text-xs text-muted-foreground">
                {formatDateTime(e.created_at)} · {e.actor ?? "System"}
                {e.bid_id && <> · <Link href={`/bids/${e.bid_id}`} className="font-medium text-primary hover:underline">{e.bid_number}</Link></>}
              </p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
