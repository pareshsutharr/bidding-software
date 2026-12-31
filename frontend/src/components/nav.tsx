"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Ban, BarChart3, BellRing, Boxes, BriefcaseBusiness, Building2, Database, FileQuestion, Files, FileUp, History, House, IndianRupee, ListFilter, type LucideIcon, Radar, Search, Send, Settings, Smartphone, Sparkles, Tags, TrendingUp } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { useCan } from "@/components/me";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { BidDetail, Home, MissingSummary, Work } from "@/lib/types";
import { cn } from "@/lib/utils";

export type Page = { href: string; label: string; icon: LucideIcon; needs?: string };
export type Group = Page & { pages: Page[] };

/** The whole app: five places for the daily work, and two for now and then. The first page of a group opens it. */
export const GROUPS: Group[] = [
  { href: "/", label: "Home", icon: House, pages: [] },
  {
    href: "/inbox", label: "Find bids", icon: Search, pages: [
      { href: "/inbox", label: "New bids", icon: Sparkles },
      { href: "/bids", label: "All bids", icon: ListFilter },
      { href: "/rejected", label: "Not for us", icon: Ban },
      { href: "/uploads", label: "Upload files", icon: FileUp, needs: "work_bids" },
    ],
  },
  {
    href: "/my-tenders", label: "My bids", icon: BriefcaseBusiness, pages: [
      { href: "/my-tenders", label: "In progress", icon: BriefcaseBusiness },
      { href: "/submissions", label: "Submitted and results", icon: Send },
      { href: "/tender-tracker", label: "Tender Tracker", icon: Radar },
    ],
  },
  {
    href: "/documents", label: "Documents", icon: Files, pages: [
      { href: "/documents", label: "Our papers", icon: Files },
      { href: "/missing-documents", label: "Missing papers", icon: FileQuestion },
    ],
  },
  {
    href: "/catalogue", label: "Products & prices", icon: Boxes, pages: [
      { href: "/catalogue", label: "Products", icon: Boxes },
      { href: "/past-prices", label: "Past prices", icon: TrendingUp },
      { href: "/rates", label: "Company charges", icon: IndianRupee, needs: "view_costs" },
    ],
  },
  { href: "/reports", label: "Reports", icon: BarChart3, pages: [] },
  {
    href: "/settings", label: "Settings", icon: Settings, pages: [
      { href: "/settings", label: "Settings", icon: Settings },
      { href: "/price-database", label: "Price database", icon: Database, needs: "view_costs" },
      { href: "/keywords", label: "Keywords", icon: Tags },
      { href: "/scoring", label: "Company profile and scoring", icon: Building2 },
      { href: "/alerts", label: "My alerts", icon: BellRing },
      { href: "/phone-code", label: "Phone code", icon: Smartphone },
      { href: "/activity", label: "Activity log", icon: History },
    ],
  },
];
const DAILY = 5;
const PHONE = 4;

/** Bids nobody has said yes to yet, or that were turned down, belong to "Find bids". */
export const isFound = (status: string) => ["NEW", "FILTERED_OUT", "REJECTED", "CANCELLED"].includes(status);

/** Where we are. A bid belongs to the list it is on now. */
function useGroup(): Group | undefined {
  const path = usePathname();
  const id = /^\/bids\/(\d+)$/.exec(path)?.[1] ?? "";
  // The page of the bid loads it. This only looks at what is there.
  const bid = useQuery({ queryKey: ["bid", id], queryFn: () => api<BidDetail>(`/bids/${id}`), enabled: false });
  if (id) return bid.data && GROUPS.find((g) => g.href === (isFound(bid.data.status) ? "/inbox" : "/my-tenders"));
  return GROUPS.find((g) => g.href === path || g.pages.some((p) => p.href === path));
}

export const useHome = () => useQuery({ queryKey: ["home"], queryFn: () => api<Home>("/home"), refetchInterval: 60_000 });
export const useWork = () => useQuery({ queryKey: ["work"], queryFn: () => api<Work>("/work"), refetchInterval: 60_000 });
export const useMissing = () => useQuery({ queryKey: ["missing-summary"], queryFn: () => api<MissingSummary>("/requirements/missing-summary"), refetchInterval: 120_000 });
export const needsYou = (work: Work | undefined) => work?.items.filter((i) => i.next && !i.next.waiting).length ?? 0;

/** Small numbers beside a menu entry, with the words a screen reader says. */
function useCounts(): Record<string, [number, string, string] | undefined> {
  const home = useHome();
  const work = useWork();
  return {
    "/inbox": [home.data?.new ?? 0, "new", "bg-slate-200 text-slate-700"],
    "/my-tenders": [needsYou(work.data), "need you", "bg-primary text-primary-foreground"],
  };
}

function Count({ of, className }: { of?: [number, string, string]; className?: string }) {
  if (!of?.[0]) return null;
  return <span aria-label={`${of[0]} ${of[1]}`} className={cn("rounded-full px-1.5 text-center text-[11px] leading-5 font-semibold tabular-nums", of[2], className)}>{of[0] > 99 ? "99+" : of[0]}</span>;
}

export function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  const now = useGroup();
  const counts = useCounts();
  const entry = ({ href, label, icon: Icon }: Group) => {
    const active = now?.href === href;
    return (
      <li key={href}>
        <Link href={href} onClick={onNavigate} aria-current={active ? "page" : undefined} className={cn("flex items-center gap-3 rounded-lg px-3 py-2.5 text-[0.9375rem] font-medium text-sidebar-foreground outline-none transition-colors hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50", active && "bg-sidebar-accent text-sidebar-accent-foreground hover:bg-sidebar-accent")}>
          <Icon aria-hidden className={cn("size-5 shrink-0", active ? "text-primary" : "text-muted-foreground")} />
          <span className="flex-1 truncate">{label}</span>
          <Count of={counts[href]} className="min-w-6" />
        </Link>
      </li>
    );
  };
  return (
    <nav aria-label="Main" className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-4">
      <ul className="space-y-1">{GROUPS.slice(0, DAILY).map(entry)}</ul>
      <ul className="mt-4 space-y-1 border-t pt-4">{GROUPS.slice(DAILY).map(entry)}</ul>
    </nav>
  );
}

/** The bar at the bottom of a phone, within reach of the thumb. */
export function PhoneBar({ onMore }: { onMore: () => void }) {
  const now = useGroup();
  const counts = useCounts();
  const box = "relative flex h-14 w-full flex-col items-center justify-center gap-0.5 rounded-lg text-[11px] font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50";
  const more = GROUPS.findIndex((g) => g.href === now?.href) >= PHONE;
  return (
    <nav aria-label="Main, short" className="fixed inset-x-0 bottom-0 z-30 border-t bg-card pb-[env(safe-area-inset-bottom)] lg:hidden">
      <ul className="mx-auto grid max-w-lg grid-cols-5 px-1">
        {GROUPS.slice(0, PHONE).map(({ href, label, icon: Icon }) => (
          <li key={href}>
            <Link href={href} aria-current={now?.href === href ? "page" : undefined} className={cn(box, now?.href === href ? "text-primary" : "text-muted-foreground")}>
              <Icon aria-hidden className="size-5" />{label}
              <Count of={counts[href]} className="absolute top-1 left-1/2 ml-1.5 min-w-5 text-[10px] leading-4 ring-2 ring-card" />
            </Link>
          </li>
        ))}
        <li><button type="button" onClick={onMore} className={cn(box, more ? "text-primary" : "text-muted-foreground")}><span aria-hidden className="flex h-5 items-center gap-1">{[0, 1, 2].map((i) => <span key={i} className="size-1 rounded-full bg-current" />)}</span>More</button></li>
      </ul>
    </nav>
  );
}

/** The pages of the group that is open, above the page itself. Settings has a page of its own for this, so there is only a way back. */
export function GroupPages() {
  const can = useCan();
  const path = usePathname();
  const group = useGroup();
  const missing = useMissing();
  const row = useRef<HTMLUListElement>(null);
  useEffect(() => {
    // On a phone the open page can lie outside the row.
    const bar = row.current;
    const open = bar?.querySelector("[aria-current=page]")?.getBoundingClientRect();
    if (bar && open) bar.scrollLeft += open.left - bar.getBoundingClientRect().left - (bar.clientWidth - open.width) / 2;
  }, [path]);
  if (!group || path.startsWith("/bids/")) return null;
  if (group.href === "/settings") return path === "/settings" ? null : <BackLink href="/settings">Settings</BackLink>;
  const pages = group.pages.filter((p) => !p.needs || can(p.needs));
  if (pages.length < 2) return null;
  return (
    <nav aria-label={group.label} className="mb-5 border-b">
      <ul ref={row} className="-mb-px flex gap-1 overflow-x-auto [scrollbar-width:none]">
        {pages.map((p) => (
          <li key={p.href}>
            <Link href={p.href} aria-current={path === p.href ? "page" : undefined} className={cn("flex h-11 items-center gap-1.5 border-b-2 px-3 font-medium whitespace-nowrap outline-none transition-colors focus-visible:bg-accent", path === p.href ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground")}>
              {p.label}
              {p.href === "/missing-documents" && !!missing.data?.total && <span className="rounded-full bg-red-100 px-1.5 text-xs text-red-800 tabular-nums">{formatNumber(missing.data.total)}</span>}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function BackLink({ href, children }: { href: string; children: React.ReactNode }) {
  return <Link href={href} className="mb-3 inline-flex items-center gap-1.5 rounded font-medium text-muted-foreground hover:text-foreground"><ArrowLeft aria-hidden className="size-4" />{children}</Link>;
}
