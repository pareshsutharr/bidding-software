"use client";

import { Dialog as Drawer } from "@base-ui/react/dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, BarChart3, Bell, BellRing, BookOpen, Briefcase, ChevronDown, FileQuestion, Files, FileUp, Gauge, History, Inbox, IndianRupee, KeyRound, LayoutDashboard, ListChecks, ListFilter, LogOut, Menu, Package, Send, Settings, Smartphone, Tags, TrendingUp, UserRound, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { ErrorState, Loading, useMinute } from "@/components/common";
import { Finder } from "@/components/finder";
import { PhoneCode } from "@/components/phone-code";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText } from "@/lib/api";
import { formatDateTime, initials, timeAgo } from "@/lib/format";
import type { BackupStatus, Intake as IntakeState, Me, MissingSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), staleTime: 60_000 });
/** For showing or hiding controls only. The server enforces every permission itself. */
export const useCan = () => {
  const { data } = useMe();
  return (permission: string) => data?.permissions.includes(permission) ?? false;
};

type Item = { href: string; label: string; icon: typeof Inbox; needs?: string };
const GROUPS: [string, Item[]][] = [
  ["", [{ href: "/", label: "Dashboard", icon: LayoutDashboard }]],
  ["Tenders", [
    { href: "/inbox", label: "Tender Inbox", icon: Inbox },
    { href: "/my-tenders", label: "My Tenders", icon: Briefcase },
    { href: "/rejected", label: "Rejected & Auctions", icon: Ban },
    { href: "/scoring", label: "Tender Scoring", icon: Gauge },
    { href: "/bids", label: "All bids", icon: ListFilter },
    { href: "/uploads", label: "Uploads", icon: FileUp, needs: "work_bids" },
  ]],
  ["Documents", [
    { href: "/documents", label: "Documents", icon: Files },
    { href: "/requirements", label: "Document Requirements", icon: ListChecks },
    { href: "/missing-documents", label: "Missing Documents", icon: FileQuestion },
    { href: "/packages", label: "Submission Packages", icon: Package },
  ]],
  ["Pricing", [
    { href: "/catalogue", label: "Catalogue", icon: BookOpen },
    { href: "/rates", label: "Rates", icon: IndianRupee },
    { href: "/past-prices", label: "Past Prices", icon: TrendingUp },
  ]],
  ["Results", [
    { href: "/submissions", label: "Submissions & Results", icon: Send },
    { href: "/reports", label: "Reports", icon: BarChart3 },
  ]],
  ["System", [
    { href: "/keywords", label: "Keywords & Criteria", icon: Tags },
    { href: "/activity", label: "Activity Log", icon: History },
    { href: "/settings", label: "Settings", icon: Settings, needs: "manage_settings" },
  ]],
];

function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  const can = useCan();
  const path = usePathname();
  const missing = useQuery({ queryKey: ["missing-summary"], queryFn: () => api<MissingSummary>("/requirements/missing-summary"), refetchInterval: 120_000 });
  const total = missing.data?.total ?? 0;
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    // On a low screen it can be further down. The braces matter: new browsers return a promise here, which React would call as a clean-up.
    nav.current?.querySelector("[aria-current=page]")?.scrollIntoView({ block: "nearest" });
  }, [path]);
  return (
    <nav ref={nav} aria-label="Main" className="min-h-0 flex-1 scroll-py-3 space-y-4 overflow-y-auto overscroll-contain px-3 py-4 [scrollbar-width:thin]">
      {GROUPS.map(([group, items]) => (
        <div key={group} className="space-y-0.5">
          {group && <p className="eyebrow px-3 pb-1.5">{group}</p>}
          {items.filter((l) => !l.needs || can(l.needs)).map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? path === "/" : path === href || path.startsWith(`${href}/`);
            return (
              <Link key={href} href={href} onClick={onNavigate} aria-current={active ? "page" : undefined} className={cn("flex items-center gap-3 rounded-lg px-3 py-1.5 font-medium text-sidebar-foreground outline-none transition-colors hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50", active && "bg-sidebar-accent text-sidebar-accent-foreground hover:bg-sidebar-accent")}>
                <Icon aria-hidden className={cn("size-4 shrink-0", active ? "text-primary" : "text-muted-foreground")} />
                <span className="flex-1 truncate">{label}</span>
                {href === "/missing-documents" && total > 0 && <span aria-label={`${total} missing`} className="rounded-full bg-red-700 dark:bg-red-600 px-1.5 text-[11px] leading-4.5 font-semibold text-white tabular-nums">{total > 99 ? "99+" : total}</span>}
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}

function Brand() {
  return (
    <p className="flex h-16 shrink-0 items-center gap-3 px-5">
      <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-primary text-primary-foreground shadow-xs">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" className="size-5.5"><path d="M20.5 9.6A8.9 8.9 0 1 1 17.1 4.6" /><path d="M15.9 10.4a4.2 4.2 0 1 1-1.8-2.1" /><path d="m12 12 6.8-6.8" /></svg>
      </span>
      <span><span className="block leading-tight font-semibold">GeM Bids</span><span className="block text-xs text-muted-foreground">Bid management</span></span>
    </p>
  );
}

const DOTS = { good: "bg-green-600", off: "bg-slate-300" };

/** How fresh the list of tenders is. */
function Intake() {
  const now = useMinute() * 60_000;
  const query = useQuery({ queryKey: ["intake"], queryFn: () => api<IntakeState>("/intake"), refetchInterval: 60_000 });
  if (!query.data) return null;
  const { last_added, last_pdf } = query.data;
  const lines: [keyof typeof DOTS, string][] = [
    last_added ? ["good", `Last added ${timeAgo(last_added, now)}`] : ["off", "No tenders yet"],
    last_pdf ? ["good", `Last PDF from GeM ${timeAgo(last_pdf, now)}`] : ["off", "No PDFs from GeM yet"],
  ];
  return (
    <div className="shrink-0 border-t p-3">
      <div className="space-y-1 rounded-lg border bg-background px-3 py-2.5 text-xs">
        <p className="text-muted-foreground">Tender intake</p>
        {lines.map(([dot, text]) => <p key={text} className="flex items-center gap-2"><span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", DOTS[dot])} />{text}</p>)}
      </div>
    </div>
  );
}

const roleNames = (roles: string[]) => roles.map((r) => r[0].toUpperCase() + r.slice(1)).join(", ");

export function Shell({ children }: { children: React.ReactNode }) {
  const me = useMe();
  const [menu, setMenu] = useState(false);
  const [changingPassword, setChangingPassword] = useState(false);
  const [savingCodes, setSavingCodes] = useState(false); // the recovery codes are shown once, so do not move on by itself
  const logout = useMutation({
    mutationFn: () => api("/auth/logout", { method: "POST" }),
    // A full page load clears everything cached for this user.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    onSuccess: () => window.location.assign("/login"),
    onError: (e) => toast.error(errorText(e)),
  });

  if (me.isPending) return <main className="p-6"><Loading /></main>;
  if (me.isError) return <main className="p-6"><ErrorState error={me.error} retry={me.refetch} /></main>;

  if (me.data.phone_code_missing || savingCodes) {
    return (
      <main className="panel mx-auto my-6 max-w-lg space-y-4 p-6 max-sm:mx-3 sm:my-16">
        <h1 className="text-xl font-semibold tracking-tight">Set up the phone code first</h1>
        <p>Your company asks for a code from your phone at every login. It takes about two minutes.</p>
        <PhoneCode onCodes={() => setSavingCodes(true)} onFinished={() => setSavingCodes(false)} />
        <Button variant="outline" onClick={() => logout.mutate()}>Log out</Button>
      </main>
    );
  }

  const pages = GROUPS.flatMap(([, items]) => items).filter((l) => !l.needs || me.data.permissions.includes(l.needs));
  return (
    <div className="lg:grid lg:min-h-dvh lg:grid-cols-[15.5rem_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-dvh flex-col border-r bg-sidebar lg:flex">
        <div className="border-b"><Brand /></div>
        <Navigation />
        <Intake />
      </aside>
      <Drawer.Root open={menu} onOpenChange={setMenu}>
        <Drawer.Portal>
          <Drawer.Backdrop className="fixed inset-0 z-40 bg-slate-900/40 data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0 lg:hidden" />
          <Drawer.Popup className="fixed inset-y-0 left-0 z-50 flex w-72 max-w-[85vw] flex-col bg-sidebar shadow-2xl outline-none data-open:animate-in data-open:slide-in-from-left data-closed:animate-out data-closed:slide-out-to-left lg:hidden">
            <Drawer.Title className="sr-only">Menu</Drawer.Title>
            <div className="flex items-center justify-between border-b pr-3"><Brand /><Drawer.Close render={<Button variant="ghost" size="icon" aria-label="Close the menu" />}><X /></Drawer.Close></div>
            <Navigation onNavigate={() => setMenu(false)} />
            <Intake />
          </Drawer.Popup>
        </Drawer.Portal>
      </Drawer.Root>
      <div className="min-w-0">
      <header className="sticky top-0 z-20 flex h-16 items-center gap-2 border-b bg-card px-3 sm:gap-3 sm:px-6">
        <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Menu" aria-expanded={menu} onClick={() => setMenu(true)}><Menu /></Button>
        <Finder pages={pages} />
        <span className="hidden flex-1 sm:block" />
        <ThemeToggle />
        <Notifications />
        <span aria-hidden className="hidden h-6 w-px bg-border sm:block" />
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button variant="ghost" className="h-11 gap-2.5 px-1.5 sm:pr-2" />}>
            <span aria-hidden className="grid size-8 place-items-center rounded-full bg-emerald-100 text-xs font-semibold text-emerald-800">{initials(me.data.name)}</span>
            <span className="text-left max-sm:sr-only"><span className="block max-w-40 truncate leading-tight">{me.data.name}</span><span aria-hidden className="block max-w-40 truncate text-xs leading-tight font-normal text-muted-foreground">{roleNames(me.data.roles)}</span></span>
            <ChevronDown aria-hidden className="text-muted-foreground max-sm:hidden" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-60">
            <p className="mb-1 flex items-center gap-2 border-b px-1.5 pt-1 pb-2.5 text-xs text-muted-foreground">
              <UserRound aria-hidden className="size-4 shrink-0" />
              <span className="min-w-0 break-words">{me.data.email}<br />Role: {roleNames(me.data.roles)}</span>
            </p>
            <DropdownMenuItem render={<Link href="/alerts" />}>
              <BellRing /> My alerts
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => setChangingPassword(true)}>
              <KeyRound /> Change password
            </DropdownMenuItem>
            <DropdownMenuItem render={<Link href="/phone-code" />}>
              <Smartphone /> Phone code: {me.data.phone_code ? "on" : "off"}
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => logout.mutate()}>
              <LogOut /> Log out
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>
      <BackupWarning />
      <main className="mx-auto w-full max-w-[1600px] px-3 py-5 sm:p-6">{children}</main>
      </div>
      <PasswordDialog withCode={me.data.phone_code} open={changingPassword} onOpenChange={setChangingPassword} />
    </div>
  );
}

/** Stays on every page of an admin until a backup works again, because a bell is easily missed. */
function BackupWarning() {
  const can = useCan();
  const query = useQuery({ queryKey: ["backups"], queryFn: () => api<BackupStatus>("/backups"), enabled: can("manage_settings"), refetchInterval: 300_000 });
  if (!query.data?.warning) return null;
  return (
    <p role="status" className="border-b border-red-200 bg-red-50 px-3 py-2.5 text-red-800 sm:px-6">
      {query.data.warning} <Link href="/settings?tab=backups" className="font-medium underline">See the backups</Link>
    </p>
  );
}

type NotificationPage = {
  items: { id: number; bid_id: number | null; link: string | null; message: string; read_at: string | null; created_at: string }[];
  unread: number;
};

function Notifications() {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api<NotificationPage>("/notifications"),
    refetchInterval: 60_000,
  });
  const read = useMutation({
    mutationFn: () => api("/notifications/read", { method: "POST" }),
    onSettled: () => client.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const unread = query.data?.unread ?? 0;
  return (
    <DropdownMenu onOpenChange={(open) => !open && unread > 0 && read.mutate()}>
      <DropdownMenuTrigger render={<Button variant="ghost" size="icon" aria-label={`Notifications, ${unread} unread`} className="relative" />}>
        <Bell />
        {unread > 0 && (
          <span aria-hidden className="absolute top-0.5 right-0 min-w-4 rounded-full bg-red-600 px-1 text-[10px] leading-4 font-semibold text-white ring-2 ring-card">{unread > 99 ? "99+" : unread}</span>
        )}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-[min(28rem,70dvh)] w-92 max-w-[calc(100vw-1.5rem)] overflow-y-auto">
        <p className="mb-1 border-b px-2 pt-1 pb-2 font-semibold">Notifications</p>
        {query.isError && <p className="p-3 text-red-700">{errorText(query.error)}</p>}
        {query.data?.items.length === 0 && <p className="p-3 text-muted-foreground">No notifications yet.</p>}
        {query.data?.items.map((n) => ({ ...n, to: n.link ?? (n.bid_id ? `/bids/${n.bid_id}` : null) })).map((n) => (
          <DropdownMenuItem key={n.id} className="items-start gap-2.5 px-2 py-2" render={n.to ? <Link href={n.to} /> : undefined}>
            <span aria-hidden className={cn("mt-1.5 size-2 shrink-0 rounded-full", n.read_at ? "bg-slate-200" : "bg-primary")} />
            <span className={cn("block min-w-0 break-words", !n.read_at && "font-medium")}>
              {n.message}
              <span className="block text-xs font-normal text-muted-foreground">{formatDateTime(n.created_at)}</span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function PasswordDialog({ withCode, open, onOpenChange }: { withCode: boolean; open: boolean; onOpenChange: (open: boolean) => void }) {
  const save = useMutation({
    mutationFn: (form: FormData) => api("/auth/password", { method: "POST", body: Object.fromEntries(form) }),
    onSuccess: () => {
      toast.success("Password changed. Other devices have been logged out.");
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate(new FormData(e.currentTarget));
          }}
        >
          <DialogHeader>
            <DialogTitle>Change password</DialogTitle>
          </DialogHeader>
          <div className="space-y-1">
            <Label htmlFor="current_password">Current password</Label>
            <Input id="current_password" name="current_password" type="password" autoComplete="current-password" required />
          </div>
          <div className="space-y-1">
            <Label htmlFor="new_password">New password (at least 12 characters)</Label>
            <Input id="new_password" name="new_password" type="password" autoComplete="new-password" minLength={12} required />
          </div>
          {withCode && (
            <div className="space-y-1">
              <Label htmlFor="password_code">Code from your phone, or a recovery code</Label>
              <Input id="password_code" name="code" autoComplete="one-time-code" maxLength={40} required />
            </div>
          )}
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="submit" disabled={save.isPending}>Change password</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
