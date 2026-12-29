"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { ErrorState, FactGrid, Loading, selectClass, factGrid, Section } from "@/components/common";
import { useOpenFile } from "@/components/files";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, errorText } from "@/lib/api";
import { formatDateTime, formatFact, formatMoney, toIstInput } from "@/lib/format";
import type { Fact, SourceDetails } from "@/lib/types";

const SOURCES: Record<string, string> = { pdf: "Bid PDF", gem_list: "GeM's bid list", manual: "Entered or uploaded by your team", mock: "Invented test data", apify: "Apify (unofficial)", tender_iq: "GeM Tender IQ, not checked here" };
const Missing = ({ children }: { children: React.ReactNode }) => <span className="text-muted-foreground italic">{children}</span>;

/** Text inside a card. */
const Words = ({ children }: { children: React.ReactNode }) => <div className="space-y-2 px-5 py-4">{children}</div>;

function Facts({ data, section, bidId }: { data: SourceDetails; section: string; bidId: string }) {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const open = useOpenFile();
  const [editing, setEditing] = useState<Fact | null>(null);
  const save = useMutation({
    mutationFn: ({ fact, value }: { fact: Fact; value?: string | boolean | null }) =>
      value === undefined ? api(`/bids/${bidId}/facts/${fact.key}/use`, { method: "POST" }) : api(`/bids/${bidId}/facts/${fact.key}`, { method: "PUT", body: { value } }),
    onSuccess: () => { client.invalidateQueries(); setEditing(null); toast.success("Saved."); },
    onError: (e) => { if (!editing) toast.error(errorText(e)); },
  });
  return (
    <>
      <dl className={`${factGrid} sm:grid-cols-2 xl:grid-cols-3`}>
        {data.facts.filter((f) => f.section === section).map((f) => (
          <div key={f.key} className="bg-card px-5 py-3.5">
            <dt className="flex items-start justify-between gap-2 text-xs text-muted-foreground">
              {f.label}
              {can && !f.on_bid && <button type="button" className="rounded font-medium text-primary hover:underline" aria-label={`Correct ${f.label}`} onClick={() => { save.reset(); setEditing(f); }}>{f.values.length ? "Correct" : "Enter"}</button>}
            </dt>
            {f.values.length === 0 && <dd><Missing>{data.document_read_at ? "Not found" : "Not read yet"}</Missing></dd>}
            {(f.differs ? f.values : f.values.slice(0, 1)).map((v, i) => {
              const used = i === 0 && f.in_use;
              const fromPdf = v.source === "pdf";
              return (
                <dd key={v.source} className={i ? "mt-2 border-t pt-2 text-muted-foreground" : ""}>
                  <span className="break-words whitespace-pre-line">{formatFact(f.kind, v.value)}</span>
                  <span className="block text-xs text-muted-foreground">
                    {SOURCES[v.source] ?? v.source}
                    {fromPdf && v.page != null && v.file_id == null && `, page ${v.page}`}
                    {fromPdf && v.file_id != null && v.page != null && <>, <button type="button" className="text-primary underline" onClick={() => open.mutate({ path: `/bids/${bidId}/documents/${v.file_id}/link`, page: v.page })}>page {v.page}</button></>}
                  </span>
                  {fromPdf && v.quote && <span className="block text-xs break-words text-muted-foreground">“{v.quote}”</span>}
                  {fromPdf && v.checked === false && <span className="block text-xs font-medium text-amber-800">{used ? "Check this by hand: it could not be proven from the PDF's text." : "Not used: it could not be proven from the PDF's text. Check it by hand."}</span>}
                  {can && fromPdf && !used && <Button size="xs" variant="outline" className="mt-1" disabled={save.isPending} aria-label={`Use the PDF value for ${f.label}`} onClick={() => save.mutate({ fact: f, value: f.on_bid ? undefined : v.value })}>Use this value</Button>}
                </dd>
              );
            })}
            {f.differs && f.in_use && <dd className="mt-1 text-xs font-medium text-amber-800">These differ. The first value is used.</dd>}
          </div>
        ))}
      </dl>
      {editing && (
        <Dialog open onOpenChange={(o) => !o && setEditing(null)}>
          <DialogContent>
            <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate({ fact: editing, value: String(new FormData(e.currentTarget).get("value") ?? "") || null }); }}>
              <DialogHeader><DialogTitle>{editing.label}</DialogTitle><DialogDescription>Your value is used in place of the PDF&apos;s. Leave it empty to remove your value.</DialogDescription></DialogHeader>
              <FactInput fact={editing} />
              {save.isError && <ErrorState error={save.error} />}
              <DialogFooter><Button type="button" variant="outline" onClick={() => setEditing(null)}>Cancel</Button><Button type="submit" disabled={save.isPending}>Save</Button></DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

function FactInput({ fact }: { fact: Fact }) {
  const now = fact.values[0]?.value ?? "";
  const label = fact.kind === "money" ? "Value (₹)" : fact.kind === "date" ? "Date and time (IST)" : "Value";
  return (
    <div className="space-y-1">
      <Label htmlFor="fact-value">{label}</Label>
      {fact.kind === "yes_no" ? (
        <select id="fact-value" name="value" className={`${selectClass} w-full`} defaultValue={now === "" ? "" : now ? "yes" : "no"}><option value="">Not known</option><option value="yes">Yes</option><option value="no">No</option></select>
      ) : fact.kind === "text" ? <Textarea id="fact-value" name="value" defaultValue={String(now)} maxLength={4000} rows={4} />
        : fact.kind === "date" ? <Input id="fact-value" name="value" type="datetime-local" defaultValue={toIstInput(now ? String(now) : null)} />
        : <Input id="fact-value" name="value" inputMode="decimal" defaultValue={String(now)} />}
    </div>
  );
}

const cell = "px-4 py-3 align-top";
const External = ({ url, children }: { url: string; children: React.ReactNode }) => (
  <a href={url} target="_blank" rel="noopener noreferrer" className="wrap-anywhere text-primary underline underline-offset-4">{children}</a>
);

type FoundLink = NonNullable<SourceDetails["links"]>[number];
/** GeM's own specification of a product type. A bid has one link for each item, so there can be many. */
const isSpecification = (l: FoundLink) => !!l.label?.startsWith("GeM category specification");
const Links = ({ links }: { links: FoundLink[] }) => (
  <ul className="space-y-1">
    {links.map((l, i) => <li key={i}><External url={l.url}>{l.label ?? l.url}</External>{l.page != null && <span className="text-xs text-muted-foreground"> · page {l.page}</span>}</li>)}
  </ul>
);

export function DetailsTab({ id }: { id: string }) {
  const details = useQuery({
    queryKey: ["source-details", id],
    queryFn: () => api<SourceDetails>(`/bids/${id}/source-details`),
  });
  if (details.isPending) return <Loading />;
  if (details.isError) return <ErrorState error={details.error} retry={details.refetch} />;
  const d = details.data;
  const specifications = d.links?.filter(isSpecification) ?? [];
  const atc = d.links?.find((l) => l.label === "Buyer's added terms (ATC) file");
  const missing = <Words><Missing>{d.document_read_at ? "Not found" : "Not read yet"}</Missing></Words>;

  return (
    <div className="space-y-5">
      <p className="text-muted-foreground">
        {d.document_read_at ? `Details read ${formatDateTime(d.document_read_at)}` : "The bid document has not been read yet. Add its PDF from GeM on the Documents tab, or enter values by hand."}
      </p>

      <Section title="Eligibility"><Facts data={d} section="eligibility" bidId={id} /></Section>
      <Section title="Money terms"><Facts data={d} section="money" bidId={id} /></Section>
      <Section title="Dates"><Facts data={d} section="dates" bidId={id} /></Section>

      <Section title="Special conditions"><Facts data={d} section="conditions" bidId={id} /></Section>
      <Section title="Delivery"><Facts data={d} section="delivery" bidId={id} /></Section>

      <Section title="Buyer's added terms (ATC)">
        {atc && <p className="border-b bg-amber-50 px-5 py-2.5 text-amber-900">The buyer added more terms in a separate file. <External url={atc.url}>Open it on GeM</External>, then add it on the Documents tab.</p>}
        {d.terms?.length ? <ol className="list-decimal space-y-2 py-4 pr-5 pl-10">{d.terms.map((t, i) => <li key={i} className="break-words whitespace-pre-line">{t.text}{t.page != null && <span className="text-xs text-muted-foreground"> · page {t.page}</span>}</li>)}</ol> : missing}
      </Section>

      <Section title="Documents and links">
        {d.document_url || d.links?.length ? (
          <Words>
            {d.document_url && <p><External url={d.document_url}>Bid document on GeM</External></p>}
            {d.links?.length ? (
              <>
                <Links links={d.links.filter((l) => !isSpecification(l))} />
                {specifications.length > 3
                  ? <details><summary className="cursor-pointer font-medium text-primary">{specifications.length} GeM specification links, one for each item</summary><div className="mt-2"><Links links={specifications} /></div></details>
                  : <Links links={specifications} />}
                <p className="text-xs text-muted-foreground">These links were found inside the bid document. Check the address before opening one.</p>
              </>
            ) : d.document_read_at && <p><Missing>No other links were found</Missing></p>}
          </Words>
        ) : missing}
      </Section>

      <Section title="BOQ items">
        {d.boq_error && <p className="px-5 py-4 text-amber-800">The BOQ could not be read: {d.boq_error}</p>}
        {d.boq?.length ? (
          <>
            <p className="border-b bg-amber-50 px-5 py-2.5 text-amber-900">Read automatically. Check every quantity against the BOQ file before using it.</p>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[700px] text-left">
                <thead className="table-head"><tr>
                  <th className={cell}>No.</th><th className={cell}>Item</th><th className={`${cell} text-right`}>Quantity</th><th className={cell}>Unit</th><th className={cell}>Consignee</th><th className={`${cell} text-right`}>Delivery (days)</th>
                </tr></thead>
                <tbody className="divide-y">
                  {d.boq.map((line, i) => (
                    <tr key={i}>
                      <td className={cell}>{line.number ?? "—"}</td>
                      <td className={cell}>{line.title ?? line.description ?? <Missing>Not found</Missing>}{line.title && line.description && line.description !== line.title && <span className="block text-xs text-muted-foreground">{line.description}</span>}
                        {!!line.specs?.length && (
                          <details className="mt-1 text-xs">
                            <summary className="cursor-pointer font-medium text-primary">{line.specs.length} specifications</summary>
                            <dl className="mt-1.5 max-w-xl space-y-1">{line.specs.map((s, n) => <div key={n} className="grid grid-cols-2 gap-3"><dt className="text-muted-foreground">{s.name}</dt><dd className="break-words">{s.value}</dd></div>)}</dl>
                          </details>
                        )}
                      </td>
                      <td className={`${cell} text-right tabular-nums`}>{line.quantity ?? <Missing>Not found</Missing>}</td>
                      <td className={cell}>{line.unit ?? <Missing>Not found</Missing>}</td>
                      <td className={`${cell} whitespace-pre-line`}>{line.consignee ?? <Missing>Not found</Missing>}</td>
                      <td className={`${cell} text-right tabular-nums`}>{line.delivery_days ?? <Missing>Not found</Missing>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : !d.boq_error && missing}
      </Section>

      <Section title="Bid"><Facts data={d} section="bid" bidId={id} /></Section>
      {!!d.more?.length && (
        <Section title="Everything else in the bid PDF">
          <FactGrid inside className="sm:grid-cols-2 xl:grid-cols-3" facts={d.more.map((m) => [m.label, <span key={m.label} className="whitespace-pre-line">{m.value}<span className="block text-xs text-muted-foreground">page {m.page}</span></span>])} />
        </Section>
      )}

      {d.results && (
        <Section title="Published results">
          <p className="border-b px-5 py-3 text-muted-foreground">{d.results.stage && `Stage: ${d.results.stage}. `}L1 is the lowest offer. It does not prove who won.</p>
          <ul className="divide-y">
            {d.results.l1.map((o, i) => <li key={`l1-${i}`} className="px-5 py-3"><b>L1</b> {o.name ?? "Name not found"} · {o.offer === null ? "Price not found" : formatMoney(o.offer)}</li>)}
            {d.results.sellers.map((s, i) => <li key={i} className="px-5 py-3">{s.rank ?? "No rank"} · {s.name ?? "Name not found"} · {s.offer === null ? "Price not found" : formatMoney(s.offer)}{s.status && ` · ${s.status}`}</li>)}
            {d.results.l1.length + d.results.sellers.length === 0 && <li className="px-5 py-3"><Missing>No sellers published yet</Missing></li>}
          </ul>
        </Section>
      )}
    </div>
  );
}
