"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Download, ExternalLink, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Deadline, ErrorState, FactGrid, Known, Loading, Section } from "@/components/common";
import { Field, moneyInput, read, readText } from "@/components/field";
import { FileButton, useOpenFile } from "@/components/files";
import { useCan } from "@/components/shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, upload } from "@/lib/api";
import { formatDateTime, formatMoney, formatNumber, formatSize, fromIstInput, toIstInput } from "@/lib/format";
import type { BidDetail, SubmissionRecord, SubmitScreen } from "@/lib/types";
import { cn } from "@/lib/utils";

export function SubmitTab({ bid, openTab }: { bid: BidDetail; openTab: (tab: string) => void }) {
  const can = useCan()("work_bids");
  const screen = useQuery({ queryKey: ["submission", String(bid.id)], queryFn: () => api<SubmitScreen>(`/bids/${bid.id}/submission`) });
  if (screen.isPending) return <Loading />;
  if (screen.isError) return <ErrorState error={screen.error} retry={screen.refetch} />;
  const s = screen.data;
  return (
    <div className="space-y-5">
      {s.record ? <Recorded bid={bid} record={s.record} /> : s.elsewhere ? <Elsewhere mark={s.elsewhere} /> : (
        <Section title="Checklist" description={`${s.checks.filter((c) => c.ok).length} of ${s.checks.length} done`}>
          <ul className="divide-y">
            {s.checks.map((c) => (
              <li key={c.label} className="flex flex-wrap items-center gap-2 px-5 py-3.5">
                {c.ok ? <Check aria-label="Done" className="size-4 shrink-0 text-green-700" /> : <TriangleAlert aria-label="Not done" className="size-4 shrink-0 text-amber-700" />}
                <span className={cn("flex-1", !c.ok && "font-medium text-amber-900")}>{c.label}</span>
                {!c.ok && c.tab && <Button size="sm" variant="outline" onClick={() => openTab(c.tab!)}>Open</Button>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Papers s={s} />
      <Products s={s} />
      {!s.record && !s.elsewhere && (
        <section aria-label="Submit on GeM" className="panel space-y-3 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <h2 className="font-semibold">Submit on GeM yourself</h2>
            <Deadline at={bid.closes_at} />
          </div>
          <ol className="list-decimal space-y-1 pl-5">
            <li>Open GeM, log in and find bid {bid.bid_number}.</li>
            <li>Choose the products above and upload the PDFs of the package.</li>
            <li>Enter the approved rates{s.total && <>, in all <b>{formatMoney(s.total)}</b></>}. EMD in this bid: <Known value={formatMoney(bid.emd_amount)} />.</li>
            <li>Submit, enter the OTP on GeM, and save the acknowledgement.</li>
            <li>Come back here and record it.</li>
          </ol>
          <a href="https://gem.gov.in" target="_blank" rel="noopener noreferrer" className={cn(buttonVariants({ variant: "outline" }))}>Open GeM <ExternalLink className="size-4" /></a>
          <p className="text-xs text-muted-foreground">This app never submits for you and never needs your GeM password or OTP. Do not type them here.</p>
        </section>
      )}
      {!s.record && !s.elsewhere && (s.blocked ? <p className="text-muted-foreground">{s.blocked}</p> : can && (
        <Section title="Record the submission"><RecordForm id={bid.id} approved={s.total!} /></Section>
      ))}
    </div>
  );
}

function Elsewhere({ mark: { app, by, at } }: { mark: NonNullable<SubmitScreen["elsewhere"]> }) {
  return (
    <section aria-label="Submission" className="panel space-y-1 p-5">
      <h2 className="font-semibold">Submitted before this app was used</h2>
      <p>{by ?? "Someone"} marked this tender as submitted in {app} on {formatDateTime(at)}. The bid itself may have been submitted on GeM earlier.</p>
      <p className="text-muted-foreground">{app} did not keep the GeM reference, the price or the acknowledgement, so they are not known here. Look them up on GeM. The result can be recorded on the Results tab.</p>
    </section>
  );
}

function Papers({ s }: { s: SubmitScreen }) {
  const open = useOpenFile();
  const p = s.package;
  if (!p) return null;
  return (
    <Section
      title={s.record ? "PDFs submitted" : "PDFs to upload"}
      label="PDFs to upload"
      description={`Package version ${p.version_no}`}
      action={<a href={`/api/packages/${p.id}/zip`} download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><Download aria-hidden />Download all (ZIP)</a>}
    >
      <ul className="divide-y">
        {p.sections.map((f) => (
          <li key={f.file_id} className="flex flex-wrap items-center gap-3 px-5 py-3.5">
            <span className="min-w-0 flex-1 basis-60 break-words">{f.filename} <span className="text-xs text-muted-foreground">{f.pages} {f.pages === 1 ? "page" : "pages"}, {formatSize(f.size_bytes)}</span></span>
            <Button size="sm" variant="outline" aria-label={`Open ${f.filename}`} onClick={() => open.mutate({ path: `/packages/${p.id}/files/${f.file_id}/link` })}>Open</Button>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Products({ s }: { s: SubmitScreen }) {
  if (!s.products.length) return null;
  return (
    <Section title="Products and approved rates" label="Products and rates">
      <ul className="divide-y">
        {s.products.map((p, n) => (
          <li key={n} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-5 py-3.5">
            <div className="min-w-0 flex-1 basis-60 break-words">
              <p>{n + 1}. {p.title}</p>
              <p className="text-xs text-muted-foreground">{p.product ? <>Offer: {p.product} ({p.code}) · GeM product ID: <Known value={p.gem_id} /></> : "No product confirmed"}</p>
              {p.differences.length > 0 && <p className="text-xs text-amber-800">Different from what was asked: {p.differences.join(", ")}</p>}
            </div>
            <span className="tabular-nums">{formatNumber(p.quantity)} {p.unit} × {p.rate ? <b>{formatMoney(p.rate)}</b> : <span className="text-muted-foreground italic">no approved rate</span>}{p.amount && ` = ${formatMoney(p.amount)}`}</span>
          </li>
        ))}
      </ul>
      {s.total && <p className="border-t bg-muted/40 px-5 py-3.5 text-right">Approved total, with GST: <b className="tabular-nums">{formatMoney(s.total)}</b></p>}
    </Section>
  );
}

function RecordForm({ id, approved, old, onDone }: { id: number; approved: string; old?: SubmissionRecord; onDone?: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: unknown) => api<SubmitScreen>(`/bids/${id}/submission`, { method: old ? "PUT" : "POST", body }),
    onSuccess: () => { client.invalidateQueries(); toast.success(old ? "Correction saved." : "Submission recorded. Now add the acknowledgement."); onDone?.(); },
  });
  return (
    <form
      className="space-y-4 p-5"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        // Seconds are not on the form, so an unchanged time keeps the exact one.
        const time = String(form.get("submitted_at"));
        const submitted_at = old && time === toIstInput(old.submitted_at) ? old.submitted_at : fromIstInput(time);
        save.mutate({ submitted_at, reference: readText(form, "reference"), total: read(form, "total"), note: readText(form, "note"), reason: old && readText(form, "reason") });
      }}
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <Field name="submitted_at" label="Submitted at (IST)" type="datetime-local" required defaultValue={toIstInput(old?.submitted_at ?? null)} />
        <Field name="reference" label="Reference on the acknowledgement" required minLength={3} maxLength={120} autoComplete="off" defaultValue={old?.reference} />
        <Field name="total" label="Total price shown on GeM (₹)" required {...moneyInput} defaultValue={old?.total} hint={`Approved: ${formatMoney(approved)}`} />
      </div>
      <div className="space-y-1"><Label htmlFor="note">Note (needed if the total is not the approved one)</Label><Textarea id="note" name="note" rows={2} maxLength={2000} defaultValue={old?.note ?? ""} /></div>
      {old && <Field name="reason" label="Reason for the correction" required minLength={3} maxLength={2000} />}
      {save.isError && <ErrorState error={save.error} />}
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending}>{old ? "Save correction" : "I submitted this bid on GeM"}</Button>
        {onDone && <Button type="button" variant="outline" onClick={onDone}>Cancel</Button>}
      </div>
    </form>
  );
}

function Recorded({ bid, record: r }: { bid: BidDetail; record: SubmissionRecord }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const open = useOpenFile();
  const [fixing, setFixing] = useState(false);
  const add = useMutation({
    mutationFn: (files: File[]) => upload<SubmitScreen>(`/bids/${bid.id}/submission/acknowledgement`, files),
    onSuccess: () => { client.invalidateQueries(); toast.success("Acknowledgement saved."); },
  });
  const finished = ["WON", "LOST", "DISQUALIFIED"].includes(bid.status);
  const facts: [string, React.ReactNode][] = [
    ["Submitted at", formatDateTime(r.submitted_at)],
    ["Reference", r.reference],
    ["Total on GeM", formatMoney(r.total)],
    ["Approved total", `${formatMoney(r.approved_total)} (rates version ${r.rate_version})`],
    ["Package", r.package_version ? `Version ${r.package_version}` : "No package was made"],
    ["Recorded by", `${r.recorded_by}, ${formatDateTime(r.recorded_at)}`],
  ];
  return (
    <Section title="Submitted" label="Submission">
      <FactGrid inside className="sm:grid-cols-2 lg:grid-cols-3" facts={facts} />
      {r.note && <p className="border-t px-5 py-3.5">Note: {r.note}</p>}
      {r.not_ready.length > 0 && <div className="border-t bg-amber-50 px-5 py-3.5 text-amber-900"><p className="font-medium">When this was recorded:</p><ul className="list-disc pl-5">{r.not_ready.map((x) => <li key={x}>{x}</li>)}</ul></div>}
      <div className="flex flex-wrap items-center gap-3 border-t px-5 py-3.5">
        <span className={cn("min-w-0 flex-1 basis-52 break-words", !r.acknowledgement && "font-medium text-amber-800")}>{r.acknowledgement ? `Acknowledgement: ${r.acknowledgement}` : "The acknowledgement from GeM is not added yet."}</span>
        {r.acknowledgement && <Button size="sm" variant="outline" onClick={() => open.mutate({ path: `/bids/${bid.id}/submission/acknowledgement/link` })}>Open</Button>}
        {can && <FileButton label={r.acknowledgement ? "Replace" : "Upload acknowledgement"} name="Acknowledgement file" pending={add.isPending} variant={r.acknowledgement ? "outline" : "default"} onPick={(files) => add.mutate(files)} />}
      </div>
      {add.isError && <div className="border-t p-5"><ErrorState error={add.error} /></div>}
      {can && !finished && <div className="border-t">{fixing ? <RecordForm id={bid.id} approved={r.approved_total} old={r} onDone={() => setFixing(false)} /> : <div className="px-5 py-3.5"><Button size="sm" variant="outline" onClick={() => setFixing(true)}>Correct a mistake</Button></div>}</div>}
    </Section>
  );
}
