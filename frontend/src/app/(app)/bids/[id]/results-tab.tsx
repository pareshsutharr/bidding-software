"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Deadline, Empty, ErrorState, Known, Loading, Section, selectClass } from "@/components/common";
import { Field, moneyInput, read, readText } from "@/components/field";
import { ReasonDialog } from "@/components/reason-dialog";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { formatDate, formatDateTime, formatMoney, formatNumber, fromIstInput, toIstInput } from "@/lib/format";
import { ranksByPrice } from "@/lib/ranks";
import type { BidDetail, BidResult, Clarification } from "@/lib/types";

const WAITING = ["SUBMITTED", "TECHNICAL_EVALUATION", "FINANCIAL_EVALUATION"];
const FINISHED = ["WON", "LOST", "DISQUALIFIED"];
const today = () => toIstInput(new Date().toISOString()).slice(0, 10);

/** Every form here sends something and gets the whole result back. */
function useSave(id: number, done: string, after?: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ path, method = "POST", body }: { path: string; method?: string; body: unknown }) => api<BidResult>(path, { method, body }),
    onSuccess: (data) => {
      client.setQueryData(["result", String(id)], data);
      client.invalidateQueries();
      toast.success(done);
      after?.();
    },
  });
}

export function ResultsTab({ bid }: { bid: BidDetail }) {
  const can = useCan()("work_bids");
  const result = useQuery({ queryKey: ["result", String(bid.id)], queryFn: () => api<BidResult>(`/bids/${bid.id}/result`) });
  if (result.isPending) return <Loading />;
  if (result.isError) return <ErrorState error={result.error} retry={result.refetch} />;
  const r = result.data;
  const waiting = WAITING.includes(bid.status);
  if (!waiting && !FINISHED.includes(bid.status) && !r.clarifications.length && r.qualified === null) return <Empty>Results are recorded here after the bid is submitted.</Empty>;
  return (
    <div className="space-y-5">
      <Section title="1. Technical evaluation" label="Technical evaluation">
        {r.qualified !== null ? (
          <div className="space-y-1 px-5 py-4">
            <p><b className={r.qualified ? "text-green-800" : "text-rose-800"}>{r.qualified ? "Qualified" : "Disqualified"}</b> on {r.technical_on && formatDate(r.technical_on)}{r.technical_reason && `: ${r.technical_reason}`}</p>
            {r.technical_note && <p>Note: {r.technical_note}</p>}
          </div>
        ) : !["SUBMITTED", "TECHNICAL_EVALUATION"].includes(bid.status) ? <p className="px-5 py-4 text-muted-foreground">Not recorded.</p> : can ? <Technical id={bid.id} reasons={r.disqualified_reasons} /> : <p className="px-5 py-4 text-muted-foreground">Waiting for the buyer.</p>}
      </Section>

      {(waiting || r.clarifications.length > 0) && <Clarifications id={bid.id} rows={r.clarifications} canAdd={can && waiting} can={can} />}

      {(bid.status === "FINANCIAL_EVALUATION" || FINISHED.includes(bid.status)) && (
        <Section title="2. Bidders and prices" label="Bidders and prices"><Bidders key={JSON.stringify(r.bidders)} bid={bid} result={r} can={can} /></Section>
      )}

      {(bid.status === "FINANCIAL_EVALUATION" || r.outcome) && (
        <Section title="3. Final result" label="Final result">
          {r.outcome ? (
            <div className="space-y-1 px-5 py-4">
              <p><b className={r.outcome === "won" ? "text-green-800" : "text-rose-800"}>{r.outcome === "won" ? "Won" : "Lost"}</b> on {r.result_on && formatDate(r.result_on)}{r.loss_reason && `: ${r.loss_reason}`}</p>
              {r.outcome === "won" && <p>Order value: <Known value={formatMoney(r.order_value)} /></p>}
              {r.result_note && <p>Note: {r.result_note}</p>}
            </div>
          ) : can ? <Final id={bid.id} result={r} /> : <p className="px-5 py-4 text-muted-foreground">Waiting for the buyer.</p>}
        </Section>
      )}
    </div>
  );
}

function ReasonFields({ reasons }: { reasons: Record<string, string> }) {
  return (
    <div className="space-y-1">
      <Label htmlFor="reason-key">Reason</Label>
      <select id="reason-key" name="reason" required defaultValue="" className={`${selectClass} w-full`}>
        <option value="" disabled>Choose a reason</option>
        {Object.entries(reasons).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
    </div>
  );
}

function Choice({ name, options, value, onChange }: { name: string; options: [string, string][]; value: string; onChange: (v: string) => void }) {
  return (
    <fieldset className="flex flex-wrap gap-x-6 gap-y-2">
      <legend className="sr-only">{name}</legend>
      {options.map(([key, label]) => <label key={key} className="flex items-center gap-2 py-1"><input type="radio" name={name} required value={key} checked={value === key} onChange={() => onChange(key)} className="size-4" />{label}</label>)}
    </fieldset>
  );
}

function Technical({ id, reasons }: { id: number; reasons: Record<string, string> }) {
  const [choice, setChoice] = useState("");
  const save = useSave(id, "Technical result recorded.");
  return (
    <form className="space-y-4 p-5" onSubmit={(e) => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      save.mutate({ path: `/bids/${id}/result/technical`, body: { qualified: choice === "yes", decided_on: form.get("decided_on"), reason: form.get("reason"), note: readText(form, "note") } });
    }}>
      <Choice name="Technical result" value={choice} onChange={setChoice} options={[["yes", "We are qualified"], ["no", "We are disqualified"]]} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field name="decided_on" label="Date on GeM" type="date" required defaultValue={today()} max={today()} />
        {choice === "no" && <ReasonFields reasons={reasons} />}
      </div>
      <div className="space-y-1"><Label htmlFor="technical-note">Note (optional)</Label><Textarea id="technical-note" name="note" rows={2} maxLength={2000} /></div>
      {save.isError && <ErrorState error={save.error} />}
      <Button type="submit" disabled={save.isPending}>Save technical result</Button>
    </form>
  );
}

function Final({ id, result: r }: { id: number; result: BidResult }) {
  const [choice, setChoice] = useState("");
  const save = useSave(id, "Final result recorded.");
  const ours = r.bidders.find((b) => b.is_us)?.total ?? r.submitted_total;
  return (
    <form className="space-y-4 p-5" onSubmit={(e) => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      save.mutate({ path: `/bids/${id}/result/final`, body: { won: choice === "won", decided_on: form.get("decided_on"), reason: form.get("reason"), note: readText(form, "note"), order_value: read(form, "order_value") } });
    }}>
      <p className="text-muted-foreground">Record what the buyer decided on GeM. The lowest price wins only among qualified bidders, and the bid&apos;s own terms can change that.</p>
      <Choice name="Final result" value={choice} onChange={setChoice} options={[["won", "We won"], ["lost", "We lost"]]} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field name="decided_on" label="Date on GeM" id="final-date" type="date" required defaultValue={today()} max={today()} />
        {choice === "won" && <Field name="order_value" label="Order value with GST (₹)" {...moneyInput} hint={`Leave empty if not known.${ours ? ` Our price: ${formatMoney(ours)}` : ""}`} />}
        {choice === "lost" && <ReasonFields reasons={r.loss_reasons} />}
      </div>
      <div className="space-y-1"><Label htmlFor="final-note">Note (optional)</Label><Textarea id="final-note" name="note" rows={2} maxLength={2000} /></div>
      {save.isError && <ErrorState error={save.error} />}
      <Button type="submit" disabled={save.isPending}>Save final result</Button>
    </form>
  );
}

function Clarifications({ id, rows, can, canAdd }: { id: number; rows: Clarification[]; can: boolean; canAdd: boolean }) {
  const [editing, setEditing] = useState<Clarification | "new" | null>(null);
  const [answering, setAnswering] = useState<Clarification | null>(null);
  const save = useSave(id, "Saved.", () => { setEditing(null); setAnswering(null); });
  return (
    <Section title="Questions from the buyer" label="Clarifications" action={canAdd && !editing && <Button size="sm" variant="outline" onClick={() => { save.reset(); setEditing("new"); }}>Add a question</Button>}>
      {rows.length > 0 && (
        <ul className="divide-y">
          {rows.map((c) => (
            <li key={c.id} className="flex flex-wrap items-start gap-3 px-5 py-3.5">
              <div className="min-w-0 flex-1 basis-60 break-words">
                <p>{c.question}</p>
                {c.answered_at && <p className="text-xs text-muted-foreground">Answered on GeM, marked {formatDateTime(c.answered_at)}{c.answer && `: ${c.answer}`}</p>}
              </div>
              {!c.answered_at && <Deadline at={c.due_at} past="Late" exact />}
              {can && (c.answered_at
                ? <Button size="sm" variant="outline" disabled={save.isPending} onClick={() => save.mutate({ path: `/clarifications/${c.id}/answer`, method: "PUT", body: { answered: false } })}>Mark as not answered</Button>
                : <span className="flex gap-2"><Button size="sm" onClick={() => { save.reset(); setAnswering(c); }}>Mark as answered</Button><Button size="sm" variant="outline" onClick={() => { save.reset(); setEditing(c); }}>Edit</Button></span>)}
            </li>
          ))}
        </ul>
      )}
      {rows.length === 0 && !editing && <p className="px-5 py-4 text-muted-foreground">None recorded.</p>}
      {editing && (
        <form key={editing === "new" ? "new" : editing.id} className="space-y-4 border-t p-5" onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          const body = { question: readText(form, "question"), due_at: fromIstInput(String(form.get("due_at"))) };
          save.mutate(editing === "new" ? { path: `/bids/${id}/clarifications`, body } : { path: `/clarifications/${editing.id}`, method: "PUT", body });
        }}>
          <div className="space-y-1"><Label htmlFor="question">What the buyer asks</Label><Textarea id="question" name="question" required minLength={3} maxLength={5000} rows={2} defaultValue={editing === "new" ? "" : editing.question} /></div>
          <Field name="due_at" label="Answer by (IST)" type="datetime-local" required defaultValue={editing === "new" ? "" : toIstInput(editing.due_at)} />
          {save.isError && <ErrorState error={save.error} />}
          <div className="flex gap-2"><Button type="submit" disabled={save.isPending}>Save question</Button><Button type="button" variant="outline" onClick={() => setEditing(null)}>Cancel</Button></div>
        </form>
      )}
      {save.isError && !editing && !answering && <div className="border-t p-5"><ErrorState error={save.error} /></div>}
      {answering && <ReasonDialog title="Mark as answered" description="Answer the buyer on GeM first. This only notes that it was done." required={false} pending={save.isPending} error={save.error} onConfirm={(answer) => save.mutate({ path: `/clarifications/${answering.id}/answer`, method: "PUT", body: { answered: true, answer } })} onClose={() => setAnswering(null)} />}
    </Section>
  );
}

type Row = { key: number; name: string; qualified: string; total: string; rank: string };
const QUALIFIED: [string, string][] = [["", "Not known"], ["yes", "Qualified"], ["no", "Disqualified"]];
const plain = (text: string) => text.replaceAll(",", "").trim();

function Bidders({ bid, result: r, can }: { bid: BidDetail; result: BidResult; can: boolean }) {
  const [editing, setEditing] = useState(false);
  if (editing) return <BidderForm bid={bid} result={r} onDone={() => setEditing(false)} />;
  return (
    <>
      <div className="space-y-3 px-5 py-4">
        {r.warnings.map((w) => <p key={w} className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900">{w}</p>)}
        <div className="flex flex-wrap items-center justify-between gap-3">
          {r.bidders.length === 0 ? <p className="text-muted-foreground">Not entered yet. Copy them from GeM once the prices are shown there.</p>
            : <p>{r.our_rank ? <>We are <b>L{r.our_rank}</b></> : "Our rank is not known"}{r.gap_percent !== null && r.our_rank !== 1 && <>, <b>{formatNumber(r.gap_percent)}%</b> above L1</>}.</p>}
          {can && <Button size="sm" variant="outline" onClick={() => setEditing(true)}>{r.bidders.length ? "Change bidders" : "Enter bidders"}</Button>}
        </div>
      </div>
      {r.bidders.length > 0 && (
        <div className="overflow-x-auto border-t"><table className="w-full text-left">
          <thead className="table-head"><tr><th className="px-5 py-3">Rank</th><th className="px-4 py-3">Bidder</th><th className="px-4 py-3">Technical</th><th className="px-5 py-3 text-right">Total price</th></tr></thead>
          <tbody className="divide-y">{r.bidders.map((b) => (
            <tr key={b.name + b.is_us} className={b.is_us ? "bg-accent/60 font-medium" : ""}>
              <td className="px-5 py-3">{b.rank ? `L${b.rank}` : "–"}</td><td className="px-4 py-3 break-words">{b.name}</td>
              <td className="px-4 py-3">{b.qualified === null ? <Known value={null} /> : b.qualified ? "Qualified" : "Disqualified"}</td>
              <td className="px-5 py-3 text-right tabular-nums"><Known value={formatMoney(b.total)} /></td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
    </>
  );
}

function BidderForm({ bid, result: r, onDone }: { bid: BidDetail; result: BidResult; onDone: () => void }) {
  const out = bid.status === "DISQUALIFIED";
  const us = r.bidders.find((b) => b.is_us);
  const [ours, setOurs] = useState({ total: us?.total ?? r.submitted_total ?? "", rank: us?.rank ? String(us.rank) : "" });
  const [rows, setRows] = useState<Row[]>(() => {
    const saved = r.bidders.filter((b) => !b.is_us).map((b, key) => ({ key, name: b.name, qualified: b.qualified === null ? "" : b.qualified ? "yes" : "no", total: b.total ?? "", rank: b.rank ? String(b.rank) : "" }));
    return saved.length ? saved : [{ key: 0, name: "", qualified: "", total: "", rank: "" }];
  });
  const save = useSave(bid.id, "Bidders saved.", onDone);
  const change = (key: number, part: Partial<Row>) => setRows(rows.map((row) => (row.key === key ? { ...row, ...part, ...(part.qualified === "no" ? { rank: "" } : {}) } : row)));
  const rankAll = () => {
    const [mine, ...others] = ranksByPrice([out ? null : plain(ours.total), ...rows.map((x) => (x.qualified === "no" ? null : plain(x.total)))]);
    setOurs({ ...ours, rank: mine });
    setRows(rows.map((row, i) => ({ ...row, rank: others[i] })));
  };
  const rankInput = { inputMode: "numeric", pattern: "[1-9][0-9]{0,2}", title: "1 for L1, 2 for L2", placeholder: "Rank", className: "w-16" } as const;
  return (
    <form className="space-y-4 p-5" onSubmit={(e) => {
      e.preventDefault();
      const number = (text: string) => (text.trim() ? Number(text) : null);
      save.mutate({ path: `/bids/${bid.id}/result/bidders`, method: "PUT", body: {
        ours: { total: plain(ours.total) || null, rank: number(ours.rank) },
        others: rows.filter((x) => x.name.trim()).map((x) => ({ name: x.name, qualified: x.qualified ? x.qualified === "yes" : null, total: plain(x.total) || null, rank: number(x.rank) })),
      } });
    }}>
      <p className="text-muted-foreground">Copy the total price and rank as GeM shows them. After a reverse auction, use the final prices. Leave empty what is not known.</p>
      <ul className="space-y-3">
        <li className="flex flex-wrap items-center gap-2">
          <b className="min-w-0 flex-1 basis-48">Our company</b>
          <Input aria-label="Our total price" className="w-40 text-right" placeholder="Total in ₹" {...moneyInput} value={ours.total} onChange={(e) => setOurs({ ...ours, total: e.target.value })} />
          {!out && <Input aria-label="Our rank" {...rankInput} value={ours.rank} onChange={(e) => setOurs({ ...ours, rank: e.target.value })} />}
        </li>
        {rows.map((row, i) => (
          <li key={row.key} className="flex flex-wrap items-center gap-2">
            <Input aria-label={`Bidder ${i + 1} name`} className="min-w-0 flex-1 basis-48" placeholder="Bidder's name" maxLength={300} required={!!(row.total || row.rank)} value={row.name} onChange={(e) => change(row.key, { name: e.target.value })} />
            <select aria-label={`Bidder ${i + 1} technical result`} className={selectClass} value={row.qualified} onChange={(e) => change(row.key, { qualified: e.target.value })}>{QUALIFIED.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
            <Input aria-label={`Bidder ${i + 1} total price`} className="w-40 text-right" placeholder="Total in ₹" {...moneyInput} value={row.total} onChange={(e) => change(row.key, { total: e.target.value })} />
            <Input aria-label={`Bidder ${i + 1} rank`} {...rankInput} disabled={row.qualified === "no"} value={row.rank} onChange={(e) => change(row.key, { rank: e.target.value })} />
            <Button type="button" size="sm" variant="outline" aria-label={`Remove bidder ${i + 1}`} onClick={() => setRows(rows.filter((x) => x.key !== row.key))}>Remove</Button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant="outline" onClick={() => setRows([...rows, { key: Math.max(-1, ...rows.map((x) => x.key)) + 1, name: "", qualified: "", total: "", rank: "" }])}>Add bidder</Button>
        <Button type="button" size="sm" variant="outline" onClick={rankAll}>Fill ranks from prices</Button>
        <span className="text-xs text-muted-foreground">Then check the ranks against GeM.</span>
      </div>
      {save.isError && <ErrorState error={save.error} />}
      <div className="flex gap-2"><Button type="submit" disabled={save.isPending}>Save bidders</Button><Button type="button" variant="outline" onClick={onDone}>Cancel</Button></div>
    </form>
  );
}
