"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Pencil } from "lucide-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Chip, Deadline, Empty, ErrorState, FactGrid, Known, Loading, MockBadge, Section, selectClass, StatusBadge } from "@/components/common";
import { ReasonDialog } from "@/components/reason-dialog";
import { MatchReasons, ScoreRing } from "@/components/score";
import { useCan } from "@/components/shell";
import { Timeline } from "@/components/timeline";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, errorText } from "@/lib/api";
import { formatBidDate, formatBidType, formatChange, formatDateTime, formatMoney, formatNumber, formatStatus } from "@/lib/format";
import type { AuditEvent, BidAction, BidDetail, Person } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ScoreTable } from "../../scoring/score-table";
import { CatalogueTab } from "./catalogue-tab";
import { DetailsTab } from "./details-tab";
import { EditDialog } from "./edit-dialog";
import { PackageTab } from "./package-tab";
import { DocumentsTab, useFinishedReads } from "./reader";
import { RateTab } from "./rate-tab";
import { RequirementsTab, useRequirements } from "./requirements-tab";
import { ResultsTab } from "./results-tab";
import { SubmitTab } from "./submit-tab";

const NEGATIVE = new Set(["exclude", "reject", "send_back", "cancel", "withdraw_submission", "correct_result", "reinstate"]);
const TABS = ["details", "scoring", "documents", "requirements", "package", "catalogue", "rate", "submit", "results", "versions", "activity"];
const FORMS: Record<string, string> = { submit: "Record the submission", results: "Record the result" };
/** The list this tender is on now. */
function listOf(status: string): [string, string] {
  if (status === "NEW") return ["/inbox", "Back to inbox"];
  if (["FILTERED_OUT", "REJECTED"].includes(status)) return ["/rejected", "Back to rejected"];
  return status === "CANCELLED" ? ["/bids?closing=all", "Back to the list"] : ["/my-tenders", "Back to the board"];
}
const NO_DIALOG = new Set(["shortlist", "restore"]);
const LONG_TITLE = 120; // about two lines. Some buyers put 40 items in it

export default function BidPage() {
  const { id } = useParams<{ id: string }>();
  const client = useQueryClient();
  const can = useCan();
  const asked = useSearchParams().get("tab") ?? "";
  const [tab, setTab] = useState(TABS.includes(asked) ? asked : "overview");
  const requirements = useRequirements(id);
  const [wholeTitle, setWholeTitle] = useState(false);
  const open = requirements.data?.filter((r) => r.status !== "available" && r.status !== "not_needed").length ?? 0;
  useFinishedReads(id);
  const [asking, setAsking] = useState<BidAction | null>(null);
  const [editing, setEditing] = useState(false);
  const bid = useQuery({ queryKey: ["bid", id], queryFn: () => api<BidDetail>(`/bids/${id}`) });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/people"), staleTime: 300_000 });

  // On a phone the open tab can lie outside the row of tabs.
  const bar = useRef<HTMLDivElement>(null);
  const loaded = bid.isSuccess;
  useEffect(() => {
    const row = bar.current;
    const open = row?.querySelector("[aria-selected=true]")?.getBoundingClientRect();
    if (row && open) row.scrollLeft += open.left - row.getBoundingClientRect().left - (row.clientWidth - open.width) / 2;
  }, [tab, loaded]);

  const saved = (data: BidDetail) => {
    client.setQueryData(["bid", id], data);
    client.invalidateQueries(); // a move also changes the package, catalogue and rate tabs
  };
  const move = useMutation({
    mutationFn: ({ action, reason }: { action: string; reason?: string }) =>
      api<BidDetail>(`/bids/${id}/transition`, { method: "POST", body: { action, reason, from_status: bid.data!.status } }),
    onSuccess: (data) => {
      saved(data);
      setAsking(null);
      toast.success(`Bid is now: ${formatStatus(data.status)}`);
    },
    onError: (e) => {
      client.invalidateQueries({ queryKey: ["bid", id] });
      if (!asking) toast.error(errorText(e));
    },
  });
  const set = useMutation({
    mutationFn: ({ field, body }: { field: "owner" | "priority"; body: unknown }) => api<BidDetail>(`/bids/${id}/${field}`, { method: "PUT", body }),
    onSuccess: saved,
    onError: (e) => toast.error(errorText(e)),
  });
  if (bid.isPending) return <Loading />;
  if (bid.isError) return <ErrorState error={bid.error} retry={bid.refetch} />;
  const b = bid.data;
  const moves = b.actions.filter((a) => !a.form);
  const forms = [...new Set(b.actions.flatMap((a) => a.form ?? []))]; // recorded on a tab, with their facts
  const blocked = [...new Set(moves.filter((a) => a.blocked_reason).map((a) => a.blocked_reason))];
  const [list, back] = listOf(b.status);
  const asked_for = requirements.data?.length ?? 0;
  const facts: [string, string | null][] = [
    ["Category", b.category],
    ["Bid type", formatBidType(b.bid_type)],
    ["Quantity", formatNumber(b.quantity)],
    ["Estimated value", formatMoney(b.estimated_value)],
    ["EMD", formatMoney(b.emd_amount)],
    ["Reverse auction", b.reverse_auction === null ? null : b.reverse_auction ? "Yes" : "No"],
    ["Ministry", b.ministry],
    ["Department", b.department],
    ["Organisation", b.organisation],
    ["Place", [b.city, b.state].filter(Boolean).join(", ") || null],
    ["Published", formatBidDate(b.published_at)],
    ["Closing time", formatBidDate(b.closes_at)],
  ];

  return (
    <div className="space-y-4">
      <header className="space-y-2.5">
        <Link href={list} className="inline-flex items-center gap-1 rounded text-[0.8125rem] text-muted-foreground hover:text-foreground"><ArrowLeft aria-hidden className="size-4" />{back}</Link>
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
          <div className="min-w-0 flex-1 basis-80">
            <p className="flex flex-wrap items-center gap-2 text-muted-foreground"><StatusBadge status={b.status} />{b.priority && <Chip tone={b.priority === "high" ? "red" : b.priority === "medium" ? "amber" : "slate"} className="capitalize">{b.priority} priority</Chip>}<span className="tabular-nums">{b.bid_number}</span>{b.is_mock && <MockBadge />}</p>
            <h1 className={cn("mt-2 text-xl font-semibold tracking-tight break-words sm:text-[1.375rem]", !wholeTitle && "line-clamp-2")}>{b.title ?? "Item not known"}</h1>
            {(b.title?.length ?? 0) > LONG_TITLE && <button type="button" className="text-xs text-primary underline" aria-expanded={wholeTitle} onClick={() => setWholeTitle(!wholeTitle)}>{wholeTitle ? "Show less" : "Show the whole title"}</button>}
            <p className="mt-1 text-muted-foreground">{[b.organisation ?? b.ministry ?? "Buyer not known", b.city, b.state].filter(Boolean).join(" · ")}</p>
          </div>
          <div className="panel flex divide-x">
            <div className="flex items-center gap-3 px-4 py-3">
              <ScoreRing total={b.score_total} level={b.score_level} />
              <span><span className="block text-xs text-muted-foreground">Score</span><span className="font-medium capitalize">{b.score_level ?? "Not yet"}</span></span>
            </div>
            <div className="px-4 py-3"><span className="block text-xs text-muted-foreground">Closing</span><Deadline at={b.closes_at} /></div>
          </div>
        </div>
      </header>

      {b.changed_since_approval && (
        <p role="status" className="rounded-xl border border-red-200 bg-red-50 p-3 text-red-900">
          An important term changed after this bid was sent for approval. See Versions for the differences.
        </p>
      )}

      <div className="space-y-2">
        <div className="flex flex-wrap gap-2">
          {forms.map((form) => <Button key={form} onClick={() => setTab(form)}>{FORMS[form]}</Button>)}
          {moves.map((a) => (
            <Button
              key={a.action}
              variant={NEGATIVE.has(a.action) ? "outline" : "default"}
              disabled={!!a.blocked_reason || move.isPending}
              onClick={() => {
                move.reset();
                if (NO_DIALOG.has(a.action)) move.mutate({ action: a.action });
                else setAsking(a);
              }}
            >
              {a.label}
            </Button>
          ))}
          {can("work_bids") && <Button variant="outline" onClick={() => setEditing(true)}><Pencil aria-hidden />Edit details</Button>}
        </div>
        {blocked.map((reason) => <p key={reason} className="text-amber-800">{reason}</p>)}
      </div>

      <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
        <div ref={bar} className="overflow-x-auto"><TabsList variant="line">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="scoring">Scoring</TabsTrigger>
          <TabsTrigger value="documents">Documents ({b.documents.length})</TabsTrigger>
          <TabsTrigger value="requirements">Requirements ({requirements.data?.length ?? "…"}){open > 0 && <span className="rounded-full bg-amber-100 px-1.5 text-xs text-amber-900">{open} open</span>}</TabsTrigger>
          <TabsTrigger value="package">Submission Package</TabsTrigger>
          <TabsTrigger value="catalogue">Catalogue</TabsTrigger>
          <TabsTrigger value="rate">Rate</TabsTrigger>
          <TabsTrigger value="submit">Submit</TabsTrigger>
          <TabsTrigger value="results">Results</TabsTrigger>
          <TabsTrigger value="versions">Versions ({b.versions.length})</TabsTrigger>
          <TabsTrigger value="activity">Activity</TabsTrigger>
        </TabsList></div>

        <TabsContent value="overview" className="grid items-start gap-5 pt-3 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <Section title="Tender information">
            <FactGrid inside className="grid-cols-2 xl:grid-cols-3" facts={facts.map(([label, value]) => [label, <Known key={label} value={value} />])} />
          </Section>
          <div className="space-y-5">
            <Section title="Who and how urgent">
              <div className="space-y-4 p-5">
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Owner
                  <select className={`${selectClass} block w-full text-foreground`} disabled={!can("work_bids") || set.isPending} value={b.owner?.id ?? ""} onChange={(e) => set.mutate({ field: "owner", body: { owner_id: e.target.value ? Number(e.target.value) : null } })}>
                    <option value="">No owner</option>
                    {b.owner && !people.data?.some((p) => p.id === b.owner!.id) && <option value={b.owner.id}>{b.owner.name}</option>}
                    {people.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                </label>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Priority
                  <select className={`${selectClass} block w-full text-foreground`} disabled={!can("work_bids") || set.isPending} value={b.priority ?? ""} onChange={(e) => set.mutate({ field: "priority", body: { priority: e.target.value || null } })}>
                    <option value="">No priority</option>
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Low</option>
                  </select>
                </label>
              </div>
            </Section>
            <Section title="Matching keywords"><div className="px-5 py-4"><MatchReasons reasons={b.match_reasons} /></div></Section>
            {asked_for > 0 && (
              <Section title="Papers for this tender" action={<button type="button" className="rounded text-xs font-medium text-primary hover:underline" onClick={() => setTab("requirements")}>Open the list</button>}>
                <div className="space-y-2 px-5 py-4">
                  <p>{asked_for - open} of {asked_for} settled</p>
                  <span aria-hidden className="block h-1.5 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-primary" style={{ width: `${((asked_for - open) * 100) / asked_for}%` }} /></span>
                </div>
              </Section>
            )}
          </div>
        </TabsContent>

        <TabsContent value="details" className="pt-3"><DetailsTab id={id} /></TabsContent>

        <TabsContent value="scoring" className="pt-3"><ScoreTable id={id} /></TabsContent>

        <TabsContent value="requirements" className="pt-3"><RequirementsTab id={id} /></TabsContent>
        <TabsContent value="package" className="pt-3"><PackageTab id={id} /></TabsContent>
        <TabsContent value="catalogue" className="pt-3"><CatalogueTab id={id} /></TabsContent>
        <TabsContent value="rate" className="pt-3"><RateTab id={id} status={b.status} /></TabsContent>

        <TabsContent value="submit" className="pt-3"><SubmitTab bid={b} openTab={setTab} /></TabsContent>
        <TabsContent value="results" className="pt-3"><ResultsTab bid={b} /></TabsContent>

        <TabsContent value="documents" className="pt-3">
          <DocumentsTab bid={b} />
        </TabsContent>

        <TabsContent value="versions" className="pt-3">
          <ol className="panel divide-y overflow-hidden">
            {b.versions.map((v) => (
              <li key={v.version_no} className="px-5 py-3.5">
                <p>
                  <b>Version {v.version_no}</b>
                  {v.is_material && <Chip tone="red" className="ml-2">Material change</Chip>}
                  <span className="ml-2 text-xs text-muted-foreground">{formatDateTime(v.created_at)} · {v.created_by ?? "System"} · {v.source.replaceAll("_", " ")}</span>
                </p>
                {v.reason && <p className="text-muted-foreground">Reason: {v.reason}</p>}
                <ul className="mt-1">
                  {Object.entries(v.changes).map(([field, change]) => (
                    <li key={field}>{field}: <del className="text-muted-foreground">{formatChange(field, change.old)}</del> → <ins className="font-medium no-underline">{formatChange(field, change.new)}</ins></li>
                  ))}
                  {v.version_no === 1 && <li className="text-muted-foreground">First recorded</li>}
                </ul>
              </li>
            ))}
          </ol>
        </TabsContent>

        <TabsContent value="activity" className="pt-3"><Activity id={id} /></TabsContent>
      </Tabs>

      {asking && (
        <ReasonDialog
          title={asking.label}
          description={`${b.bid_number} will move to: ${formatStatus(asking.to_status)}.`}
          required={asking.reason_required}
          pending={move.isPending}
          error={move.error}
          onConfirm={(reason) => move.mutate({ action: asking.action, reason })}
          onClose={() => setAsking(null)}
        />
      )}
      {editing && <EditDialog bid={b} onClose={() => setEditing(false)} onSaved={saved} />}
    </div>
  );
}

function Activity({ id }: { id: string }) {
  const events = useQuery({ queryKey: ["activity", id], queryFn: () => api<AuditEvent[]>(`/bids/${id}/activity`) });
  if (events.isPending) return <Loading rows={3} />;
  if (events.isError) return <ErrorState error={events.error} retry={events.refetch} />;
  if (events.data.length === 0) return <Empty>Nothing has happened to this bid yet.</Empty>;
  return (
    <div className="panel p-5"><Timeline events={events.data} /></div>
  );
}
