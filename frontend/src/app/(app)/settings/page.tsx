"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, Building2, Database, DatabaseBackup, DownloadCloud, FileText, History, type LucideIcon, Mail, Pencil, Plus, RefreshCw, Smartphone, Sparkles, Tags, Users2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, Empty, ErrorState, Loading, PageHeader, Section, selectClass, Toggle, type Tone } from "@/components/common";
import { useCan, useMe } from "@/components/me";
import { BackLink } from "@/components/nav";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText } from "@/lib/api";
import { cn } from "@/lib/utils";
import { formatDateTime, formatNumber, formatStatus, initials } from "@/lib/format";
import { AiMode, AiModeState } from "./ai-mode";
import { Alerts } from "./alerts";
import { Backups } from "./backups";
import { LetterheadForm } from "./documents";
import { GemSource } from "./gem";
import type { PriceSheet, Run, Source, User } from "@/lib/types";

const ROLES: [string, string][] = [
  ["executive", "Executive: review and prepare bids"],
  ["manager", "Manager: also approve, and see costs"],
  ["admin", "Admin: users and settings only"],
];

type Place = { href: string; title: string; text: string; icon: LucideIcon; admin?: boolean; costs?: boolean; state?: React.ComponentType };
const PLACES: [string, Place[]][] = [
  ["Finding bids", [
    { href: "/keywords", title: "Keywords", text: "The words the app looks for", icon: Tags },
    { href: "/scoring", title: "Company profile and scoring", text: "What you sell, where you deliver, and how bids are scored", icon: Building2 },
    { href: "?tab=sources", title: "Fetching bids", text: "Every morning by itself, and how much it may cost", icon: DownloadCloud, admin: true },
  ]],
  ["Your company", [
    { href: "/price-database", title: "Price database", text: "Your floor and ceiling prices from Google Sheets", icon: Database, costs: true, state: PriceSheets },
    { href: "?tab=users", title: "People", text: "Who can log in, and what each person may do", icon: Users2, admin: true },
    { href: "?tab=letterhead", title: "Letterhead", text: "Printed on the letters the app writes", icon: FileText, admin: true },
    { href: "/activity", title: "Activity log", text: "Who did what, and when", icon: History },
  ]],
  ["For you", [
    { href: "/alerts", title: "My alerts", text: "Which emails you get", icon: BellRing },
    { href: "/phone-code", title: "Phone code", text: "A second lock on your login", icon: Smartphone },
  ]],
  ["The app itself", [
    { href: "?tab=reader", title: "AI mode", text: "AI reads documents by itself, and what it may cost", icon: Sparkles, admin: true, state: AiModeState },
    { href: "?tab=alerts", title: "Email", text: "Whether emails go out", icon: Mail, admin: true },
    { href: "?tab=backups", title: "Backups", text: "The last copy of your data", icon: DatabaseBackup, admin: true },
  ]],
];

const PARTS: Record<string, [string, React.ComponentType]> = {
  users: ["People", Users], letterhead: ["Letterhead", LetterheadForm], reader: ["AI mode", AiMode],
  alerts: ["Email", Alerts], backups: ["Backups", Backups], sources: ["Fetching bids", Sources],
};

export default function SettingsPage() {
  const can = useCan();
  const admin = can("manage_settings");
  const part = PARTS[useSearchParams().get("tab") ?? ""];
  if (part && !admin) return <Empty href="/settings" action="Back to Settings">Only an admin can change this.</Empty>;
  if (part) {
    const [title, Part] = part;
    return (
      <>
        <BackLink href="/settings">Settings</BackLink>
        <PageHeader title={title} />
        <Part />
      </>
    );
  }
  return (
    <>
      <PageHeader title="Settings" />
      <div className="space-y-6">
        {PLACES.map(([title, places]) => {
          const shown = places.filter((p) => (admin || !p.admin) && (!p.costs || can("view_costs")));
          return shown.length > 0 && (
            <section key={title} aria-label={title}>
              <h2 className="mb-2.5 font-semibold">{title}</h2>
              <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {shown.map(({ href, title: name, text, icon: Icon, state: State }) => (
                  <li key={href}>
                    <Link href={href.startsWith("?") ? `/settings${href}` : href} className="panel flex h-full items-center gap-4 p-4 outline-none transition-colors hover:border-primary/40 hover:bg-accent/40 focus-visible:ring-3 focus-visible:ring-ring/50">
                      <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><Icon className="size-5" /></span>
                      <span className="min-w-0"><span className="block font-medium">{name}</span><span className="block text-xs text-muted-foreground">{text}</span>{State && <State />}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </>
  );
}

/** Says "Connected" only for a sheet whose prices were really read. */
function PriceSheets() {
  const sheets = useQuery({ queryKey: ["price-sheets"], queryFn: () => api<PriceSheet[]>("/price-sheets") });
  return (
    <span className="mt-1.5 flex flex-wrap gap-1.5">
      {sheets.data?.map((s) => <Chip key={s.kind} dot tone={!s.link ? "slate" : s.error ? "red" : "green"}>{s.kind === "floor" ? "Floor" : "Ceiling"}: {!s.link ? "not connected" : s.error ? "last read failed" : "connected"}</Chip>)}
    </span>
  );
}

function Users() {
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  if (users.isPending) return <Loading />;
  if (users.isError) return <ErrorState error={users.error} retry={users.refetch} />;
  return (
    <div className="max-w-4xl space-y-5">
      <Section title="People" label="Users" count={users.data.length} description="Who can log in, and what each person may do." action={<Button size="sm" onClick={() => setEditing("new")}><Plus aria-hidden />Add user</Button>}>
        <ul className="divide-y">
          {users.data.map((u) => (
            <li key={u.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3.5">
              <span aria-hidden className={cn("grid size-9 shrink-0 place-items-center rounded-full text-xs font-semibold", u.is_active ? "bg-emerald-100 text-emerald-800" : "bg-muted text-muted-foreground")}>{initials(u.name)}</span>
              <span className="min-w-0 flex-1 basis-52">
                <span className="block font-medium">{u.name}{!u.is_active && <span className="font-normal text-muted-foreground"> (turned off)</span>}</span>
                <span className="text-xs break-all text-muted-foreground">{u.email}</span>
              </span>
              <span className="flex flex-wrap gap-1.5">{u.roles.map((r) => <Chip key={r} tone="indigo" className="capitalize">{r}</Chip>)}<Chip dot tone={u.phone_code ? "green" : "slate"}>Phone code {u.phone_code ? "on" : "off"}</Chip></span>
              <Button size="icon-sm" variant="ghost" title="Edit" aria-label={`Edit ${u.name}`} onClick={() => setEditing(u)}><Pencil aria-hidden /></Button>
            </li>
          ))}
        </ul>
      </Section>
      <PhoneCodeRule />
      {editing && <UserDialog user={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function PhoneCodeRule() {
  const client = useQueryClient();
  const me = useMe();
  const rule = useQuery({ queryKey: ["login-rules"], queryFn: () => api<{ phone_code_for: string }>("/login-rules") });
  const save = useMutation({
    mutationFn: (phone_code_for: string) => api("/login-rules", { method: "PUT", body: { phone_code_for } }),
    onSuccess: () => toast.success("Saved."),
    onError: (e) => toast.error(errorText(e)),
    onSettled: () => {
      for (const key of ["login-rules", "phone-code"]) client.invalidateQueries({ queryKey: [key] });
    },
  });
  if (rule.isPending) return <Loading rows={1} />;
  if (rule.isError) return <ErrorState error={rule.error} retry={rule.refetch} />;
  const own = me.data?.phone_code;
  return (
    <div className="panel space-y-2 p-5">
      <label className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <span className="font-medium">Who must use a phone code at login</span>
        <select className={selectClass} disabled={save.isPending || (!own && rule.data.phone_code_for === "nobody")} value={rule.data.phone_code_for} onChange={(e) => save.mutate(e.target.value)}>
          <option value="nobody">Nobody, each person decides</option>
          <option value="deciders">Managers and admins</option>
          <option value="everyone">Everyone</option>
        </select>
      </label>
      <p className="text-xs text-muted-foreground">People who must use it and have not set it up are asked to do so at once, and can do nothing else before.</p>
      {!own && <p className="text-xs text-amber-800"><Link href="/phone-code" className="underline">Turn on your own phone code</Link> first, so that you know it works.</p>}
    </div>
  );
}

function UserDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const client = useQueryClient();
  const me = useMe();
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const body: Record<string, unknown> = { name: form.get("name"), roles: form.getAll("roles") };
      if (form.get("password")) body.password = form.get("password");
      if (user) Object.assign(body, { is_active: form.get("is_active") === "on", turn_off_phone_code: form.get("turn_off_phone_code") === "on" });
      else body.email = form.get("email");
      return api(user ? `/users/${user.id}` : "/users", { method: user ? "PATCH" : "POST", body });
    },
    onSuccess: () => {
      for (const key of ["users", "people", "me"]) client.invalidateQueries({ queryKey: [key] });
      toast.success("User saved.");
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader><DialogTitle>{user ? `Edit ${user.name}` : "Add user"}</DialogTitle></DialogHeader>
          <div className="space-y-1"><Label htmlFor="name">Name</Label><Input id="name" name="name" defaultValue={user?.name} required maxLength={120} /></div>
          {!user && <div className="space-y-1"><Label htmlFor="email">Email</Label><Input id="email" name="email" type="email" required /></div>}
          <fieldset className="space-y-1">
            <legend className="mb-1 font-medium">Roles</legend>
            {ROLES.map(([value, label]) => (
              <label key={value} className="flex items-center gap-2"><input type="checkbox" name="roles" value={value} defaultChecked={user ? user.roles.includes(value) : value === "executive"} />{label}</label>
            ))}
          </fieldset>
          <div className="space-y-1">
            <Label htmlFor="password">{user ? "New password (leave empty to keep the current one)" : "First password"}</Label>
            <Input id="password" name="password" type="password" autoComplete="new-password" minLength={12} required={!user} />
            <p className="text-xs text-muted-foreground">At least 12 characters.</p>
          </div>
          {user && <label className="flex items-center gap-2"><input type="checkbox" name="is_active" defaultChecked={user.is_active} />Can log in</label>}
          {user?.phone_code && user.id !== me.data?.id && (
            <label className="flex items-center gap-2"><input type="checkbox" name="turn_off_phone_code" />Turn off their phone code (only if they lost the phone; check that it is really them)</label>
          )}
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const RUNS: Record<string, Tone> = { succeeded: "green", partial: "amber", failed: "red", running: "indigo" };

/** One run of a source, and everything that went wrong in it. */
function RunRow({ run }: { run: Run }) {
  const over = run.status !== "running" && run.status !== "queued";
  return (
    <div className="space-y-1">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Chip dot tone={RUNS[run.status] ?? "slate"}>{formatStatus(run.status)}</Chip>
        <span className="text-xs text-muted-foreground">{formatDateTime(run.started_at)}{run.attempt > 1 && ` · attempt ${run.attempt}`}</span>
        {over && run.status !== "failed" && <span className="text-xs tabular-nums">{`${formatNumber(run.created_count)} new, ${formatNumber(run.updated_count)} changed, ${formatNumber(run.unchanged_count)} unchanged, ${formatNumber(run.failed_count)} failed`}</span>}
      </p>
      {run.error && <p className="max-h-40 overflow-y-auto text-xs whitespace-pre-line text-red-800">{run.error}</p>}
    </div>
  );
}

function Sources() {
  const client = useQueryClient();
  const sources = useQuery({
    queryKey: ["sources"],
    queryFn: () => api<Source[]>("/sources"),
    refetchInterval: (q) => (q.state.data?.some((s) => s.sync_waiting) ? 2000 : 30_000),
  });
  const change = useMutation({
    mutationFn: ({ path, method, body }: { path: string; method: string; body?: unknown }) => api(`/sources/${path}`, { method, body }),
    onSettled: () => {
      client.invalidateQueries(); // turning a source on or off can change every list
    },
    onError: (e) => toast.error(errorText(e)),
  });
  if (sources.isPending) return <Loading />;
  if (sources.isError) return <ErrorState error={sources.error} retry={sources.refetch} />;
  return (
    <div className="max-w-4xl space-y-4">
      <GemSource />
      {sources.data.map((s) => (
        <section key={s.id} aria-label={s.name} className="panel overflow-hidden">
          <div className="flex flex-wrap items-center gap-3 px-5 py-4">
            <div className="flex-1 basis-60">
              <h2 className="font-semibold">{s.name}</h2>
              <p className="text-xs text-muted-foreground">Last successful sync: {s.last_success_at ? formatDateTime(s.last_success_at) : "never"}</p>
              {s.kind === "mock" && <p className="text-xs text-muted-foreground">{s.enabled ? "Mock bids are showing. Turn off to hide them everywhere." : "Mock bids are hidden everywhere. They are kept, and turning this on shows them again."}</p>}
            </div>
            <Toggle on={s.enabled} disabled={change.isPending} aria-label={`Use ${s.name}`} title={s.enabled ? "Turn off" : "Turn on"} onClick={() => change.mutate({ path: String(s.id), method: "PUT", body: { enabled: !s.enabled, interval_minutes: s.interval_minutes } })} />
            <select aria-label={`How often to sync ${s.name}`} className={selectClass} disabled={change.isPending} value={s.interval_minutes ?? ""} onChange={(e) => change.mutate({ path: String(s.id), method: "PUT", body: { enabled: s.enabled, interval_minutes: e.target.value ? Number(e.target.value) : null } })}>
              <option value="">Only when I press Sync</option>
              <option value="60">Every hour</option>
              <option value="360">Every 6 hours</option>
              <option value="1440">Every day</option>
            </select>
            <Button size="sm" disabled={!s.enabled || s.sync_waiting || change.isPending} onClick={() => change.mutate({ path: `${s.id}/sync`, method: "POST" })}><RefreshCw aria-hidden className={s.sync_waiting ? "animate-spin" : undefined} />{s.sync_waiting ? "Syncing…" : "Sync now"}</Button>
          </div>
          <ul className="divide-y border-t">
            {s.runs.map((r) => (
              <li key={r.id} className="px-5 py-3"><RunRow run={r} /></li>
            ))}
            {s.runs.length === 0 && <li className="px-5 py-3 text-muted-foreground">No syncs yet.</li>}
          </ul>
        </section>
      ))}
    </div>
  );
}
