"use client";

import { AlertTriangle, ArrowRight, ChevronDown, Inbox, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useSyncExternalStore } from "react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { errorText } from "@/lib/api";
import { formatBidDate, formatDateTime, formatNumber, formatStatus, timeLeft, timeNotKnown, UNKNOWN, type Urgency } from "@/lib/format";
import { cn } from "@/lib/utils";

const TONES: Record<string, string> = {
  NEW: "border-slate-200 bg-slate-50 text-slate-700",
  SHORTLISTED: "border-sky-200 bg-sky-50 text-sky-800",
  GO_PENDING: "border-amber-200 bg-amber-50 text-amber-800",
  PREPARING: "border-indigo-200 bg-indigo-50 text-indigo-800",
  RATE_PENDING: "border-amber-200 bg-amber-50 text-amber-800",
  READY_TO_SUBMIT: "border-teal-200 bg-teal-50 text-teal-800",
  SUBMITTED: "border-indigo-200 bg-indigo-50 text-indigo-800",
  TECHNICAL_EVALUATION: "border-violet-200 bg-violet-50 text-violet-800",
  FINANCIAL_EVALUATION: "border-violet-200 bg-violet-50 text-violet-800",
  WON: "border-green-200 bg-green-50 text-green-800",
  LOST: "border-red-200 bg-red-50 text-red-800",
  REJECTED: "border-red-200 bg-red-50 text-red-800",
  MISSED: "border-red-200 bg-red-50 text-red-800",
  DISQUALIFIED: "border-red-200 bg-red-50 text-red-800",
};

export type Tone = "slate" | "indigo" | "sky" | "green" | "amber" | "red";
const CHIPS: Record<Tone, string> = {
  slate: "border-slate-200 bg-slate-50 text-slate-700",
  indigo: "border-indigo-200 bg-indigo-50 text-indigo-800",
  sky: "border-sky-200 bg-sky-50 text-sky-800",
  green: "border-green-200 bg-green-50 text-green-800",
  amber: "border-amber-200 bg-amber-50 text-amber-800",
  red: "border-red-200 bg-red-50 text-red-800",
};
const chip = "inline-flex w-fit items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap";

/** A small label. With `dot` it says a state, without it a plain fact. */
export function Chip({ tone = "slate", dot, className, children, ...props }: { tone?: Tone; dot?: boolean } & React.ComponentProps<"span">) {
  return <span className={cn(chip, CHIPS[tone], className)} {...props}>{dot && <span aria-hidden className="size-1.5 rounded-full bg-current" />}{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={cn(chip, TONES[status] ?? TONES.NEW)}>
      <span aria-hidden className="size-1.5 rounded-full bg-current" />
      {formatStatus(status)}
    </span>
  );
}

export function MockBadge() {
  return (
    <span title="Invented test data, not a real GeM bid" className="rounded-md border border-dashed border-slate-400 px-1.5 text-[11px] text-slate-600">
      Mock
    </span>
  );
}

// One shared clock that ticks each minute, so every deadline on the page agrees.
let minute = Math.floor(Date.now() / 60_000);
const subscribe = (notify: () => void) => {
  const timer = setInterval(() => {
    minute = Math.floor(Date.now() / 60_000);
    notify();
  }, 15_000);
  return () => clearInterval(timer);
};
export const useMinute = () => useSyncExternalStore(subscribe, () => minute, () => 0);

const URGENCY: Record<Urgency, string> = {
  urgent: "font-semibold text-red-700",
  soon: "font-medium text-amber-700",
  normal: "text-foreground",
  closed: "text-muted-foreground",
  unknown: "text-muted-foreground italic",
};

/**
 * `past` is said when the time is over and someone still has to act, instead of "Closed".
 * `exact`: a person entered this time. Otherwise it is the closing time of a bid, and often only its date is known.
 * `short`: one line. The date is shown when the pointer rests on it.
 */
export function Deadline({ at, className, past, exact, short }: { at: string | null; className?: string; past?: string; exact?: boolean; short?: boolean }) {
  const left = timeLeft(at, useMinute() * 60_000, !exact && at !== null && timeNotKnown(at));
  const { text, urgency } = past && left.urgency === "closed" ? { text: past, urgency: "urgent" as const } : left;
  if (short) return <span title={at ? formatBidDate(at) : undefined} className={cn("block whitespace-nowrap", URGENCY[urgency], className)}>{text.endsWith(" left") ? `Closes in ${text.slice(0, -5)}` : text}</span>;
  return (
    <span className={cn("block whitespace-nowrap", className)}>
      <span className={URGENCY[urgency]}>{text}</span>
      {at && <span className="block text-xs text-muted-foreground">{exact ? formatDateTime(at) : formatBidDate(at)}</span>}
    </span>
  );
}

/** Missing data is shown as unknown, never as blank or zero. */
export function Known({ value }: { value: string | null }) {
  return value === null || value === UNKNOWN ? <span className="text-muted-foreground italic">{UNKNOWN}</span> : <>{value}</>;
}

export function PageHeader({ title, description, children }: { title: string; description?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1 basis-80">
        <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-muted-foreground">{description}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

/** Short facts in boxes with thin lines between them. `inside`: they already sit in a card. */
export function FactGrid({ facts, inside, className }: { facts: readonly (readonly [string, React.ReactNode])[]; inside?: boolean; className?: string }) {
  return (
    <dl className={cn(factGrid, !inside && "panel overflow-hidden", className)}>
      {facts.map(([label, value]) => (
        <div key={label} className="bg-card px-5 py-3.5"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="mt-0.5 break-words">{value}</dd></div>
      ))}
    </dl>
  );
}
export const factGrid = "grid gap-px *:shadow-[0_0_0_1px_var(--border)]";

/** On or off at once, without a Save button. */
export function Toggle({ on, className, ...props }: { on: boolean } & React.ComponentProps<"button">) {
  return (
    <button type="button" role="switch" aria-checked={on} className={cn("relative h-5 w-9 shrink-0 rounded-full outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50", on ? "bg-primary" : "bg-slate-300", className)} {...props}>
      <span aria-hidden className={cn("absolute top-0.5 left-0.5 size-4 rounded-full bg-white shadow-sm transition-transform", on && "translate-x-4")} />
    </button>
  );
}

/** A white card with a heading, used for every group of facts, rows or boxes. */
export function Section({ id, title, label = title, count, description, action, className, children }: { id?: string; title: string; label?: string; count?: number; description?: React.ReactNode; action?: React.ReactNode; className?: string; children: React.ReactNode }) {
  return (
    <section id={id} aria-label={label} className={cn("panel min-w-0 scroll-mt-20 overflow-hidden", className)}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b px-5 py-3.5">
        <div className="min-w-0">
          <h2 className="font-semibold">{title}{count !== undefined && <span className="font-normal text-muted-foreground tabular-nums"> ({formatNumber(count)})</span>}</h2>
          {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

/** A card that is closed until someone wants to see more. */
export function Fold({ id, title, note, open, className, children, ...props }: { title: string; note?: React.ReactNode } & Omit<React.ComponentProps<"details">, "title">) {
  return (
    <details id={id} open={open} className={cn("panel group/fold min-w-0 scroll-mt-20 overflow-hidden", className)} {...props}>
      <summary className="flex cursor-pointer list-none items-center gap-3 px-5 py-3.5 outline-none hover:bg-muted/40 focus-visible:bg-accent [&::-webkit-details-marker]:hidden">
        <span className="min-w-0 flex-1"><span className="font-semibold">{title}</span>{note && <span className="block text-xs text-muted-foreground">{note}</span>}</span>
        <ChevronDown aria-hidden className="size-4 shrink-0 text-muted-foreground transition-transform group-open/fold:rotate-180" />
      </summary>
      <div className="border-t">{children}</div>
    </details>
  );
}

/** Something to know before going on. */
export function Notice({ children, tone = "amber" }: { children: React.ReactNode; tone?: "amber" | "red" }) {
  return <div role="status" className={cn("rounded-xl border p-3.5", tone === "red" ? "border-red-200 bg-red-50 text-red-900" : "border-amber-200 bg-amber-50 text-amber-900")}>{children}</div>;
}

/** The link at the top right of a Section. */
export function More({ href, children }: { href: string; children: React.ReactNode }) {
  return <Link href={href} className="inline-flex items-center gap-1 rounded text-xs font-medium text-primary hover:underline">{children}<ArrowRight aria-hidden className="size-3.5" /></Link>;
}

export function Loading({ rows = 6 }: { rows?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-12 w-full rounded-xl border bg-card" />
      ))}
    </div>
  );
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-red-900">
      <AlertTriangle className="size-4 shrink-0" />
      <span className="flex-1">{errorText(error)}</span>
      {retry && (
        <Button size="sm" variant="outline" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  );
}

/** `inside`: it already sits in a card. */
export function Empty({ children, href, action, icon: Icon = Inbox, inside }: { children: React.ReactNode; href?: string; action?: string; icon?: LucideIcon; inside?: boolean }) {
  return (
    <div className={cn("flex flex-col items-center gap-3 px-6 py-12 text-center", !inside && "panel")}>
      <span className="grid size-11 place-items-center rounded-full bg-muted text-muted-foreground"><Icon aria-hidden className="size-5" /></span>
      <p className="max-w-md text-balance text-muted-foreground">{children}</p>
      {href && <Link href={href} className={buttonVariants({ size: "sm", variant: "outline" })}>{action}</Link>}
    </div>
  );
}

export const selectClass =
  "h-9 rounded-lg border border-input bg-card px-2.5 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50";
