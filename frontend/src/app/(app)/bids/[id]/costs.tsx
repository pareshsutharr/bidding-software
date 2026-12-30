"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRef, useState } from "react";
import { ErrorState, Fold, Known, Loading, Notice } from "@/components/common";
import { Field, moneyInput, read } from "@/components/field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { AuctionSheet, BidCosts, CostPart, Figures } from "@/lib/types";

// Everything in this file is for managers. The server refuses these addresses to anyone else.
export const useCosts = (id: string, enabled = true) => useQuery({ queryKey: ["bid-costs", id], queryFn: () => api<BidCosts>(`/bids/${id}/costs`), enabled });

const PARTS: [CostPart, string][] = [["purchase", "Purchase"], ["freight", "Freight"], ["installation", "Installation"], ["warranty", "Warranty"], ["other", "Other"]];
const FIGURES: [keyof Figures, string][] = [
  ["total", "Buyer pays, with GST"],
  ["before_gst", "Without GST"],
  ["goods", "Cost of items"],
  ["overhead", "Overhead"],
  ["finance", "EMD and ePBG finance"],
  ["portal", "GeM charge"],
  ["cost", "Total cost"],
  ["margin", "Margin"],
];
export const plainNumber = (value: string | null) => (value ?? "").replace(/\.0+$/, "");

export const LIMITS = [["floor_rate", "Lowest"], ["ceiling_rate", "Highest"]] as const;

/** The server replaces every value, so all of them are always sent. */
export const costsBody = (data: FormData, costs: BidCosts) => ({
  emd_paid: read(data, "emd_paid"),
  epbg_percent: read(data, "epbg_percent"),
  lines: costs.lines.map((l) => ({ line_id: l.line_id, ...Object.fromEntries([...PARTS, ...LIMITS].map(([k]) => [k, read(data, `${k}-${l.line_id}`)])) })),
});

/** Part of the price form. It stays closed, because a price can be approved without it. */
export function CostFields({ costs: d }: { costs: BidCosts }) {
  const box = useRef<HTMLDivElement>(null);
  return (
    <Fold title="Our costs" note="Optional: enter them to see the margin. Only managers can see this part." className="rounded-none border-0 border-t shadow-none" onInvalidCapture={(e) => { e.currentTarget.open = true; }}>
      <div ref={box} className="space-y-5 p-5">
        <p className="text-xs text-muted-foreground">Cost of one unit in ₹, without GST. Type 0 where there is none.</p>
        {d.lines.map((l, n) => (
          <div key={l.line_id} role="group" aria-label={`Costs of ${l.title}`} className="space-y-2">
            <p className="font-medium break-words">{n + 1}. {l.title} <span className="text-xs font-normal text-muted-foreground">{formatNumber(l.quantity)} {l.unit} · GST <Known value={l.gst_percent && `${formatNumber(l.gst_percent)}%`} /></span></p>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
              {PARTS.map(([key, label]) => (
                <div key={key} className="space-y-1">
                  <Label htmlFor={`${key}-${l.line_id}`} className="text-xs">{label}</Label>
                  <Input id={`${key}-${l.line_id}`} name={`${key}-${l.line_id}`} data-part className="text-right tabular-nums" {...moneyInput} defaultValue={plainNumber(l[key] ?? (key === "purchase" ? l.catalogue_purchase : null))} />
                  {key === "purchase" && l.purchase === null && l.catalogue_purchase && <p className="text-xs text-amber-800">From your products</p>}
                </div>
              ))}
            </div>
          </div>
        ))}
        <Button type="button" size="sm" variant="outline" onClick={() => box.current?.querySelectorAll<HTMLInputElement>("input[data-part]").forEach((i) => { if (!i.value.trim()) i.value = "0"; })}>Fill empty costs with 0</Button>
        <div className="grid gap-3 border-t pt-4 sm:grid-cols-2">
          <Field name="emd_paid" label="EMD we pay (₹)" {...moneyInput} defaultValue={plainNumber(d.emd_paid)} hint={d.bid_emd !== null ? `Leave empty to use the bid's EMD: ${formatMoney(d.bid_emd)}. Type 0 if you are exempt.` : "The bid's EMD is not known. Type 0 if there is none."} />
          <Field name="epbg_percent" label="ePBG %" inputMode="decimal" pattern="[0-9]{1,3}([.][0-9]{1,3})?" title="A number such as 5" defaultValue={plainNumber(d.epbg_percent)} hint={d.bid_epbg_percent !== null ? `Leave empty to use the bid's: ${formatNumber(d.bid_epbg_percent)}%.` : "The bid's ePBG is not known. Type 0 if there is none."} />
        </div>
      </div>
    </Fold>
  );
}

export function MarginTable({ costs: d, go }: { costs: BidCosts; go: (tab: string) => void }) {
  const columns = [["Lowest rate", d.at_floor], ["Our price", d.at_latest], ["Highest rate", d.at_ceiling]] as const;
  if (d.missing.length > 0) {
    if (d.lines.every((l) => l.purchase === null)) return null; // nobody started with the costs
    return (
      <Notice>
        <p className="font-medium">The margin cannot be worked out yet. Still needed:</p>
        <ul className="list-disc pl-5">{d.missing.map((m) => <li key={m}>{m}</li>)}</ul>
        {d.missing.some((m) => m.startsWith("Charges")) && <p className="mt-1"><Link href="/rates" className="underline">Open Company charges</Link></p>}
        {d.missing.some((m) => m.endsWith("GST %")) && <p className="mt-1">GST is part of the product. <button type="button" className="underline" onClick={() => go("catalogue")}>Open the products</button></p>}
      </Notice>
    );
  }
  const at = d.at_latest;
  return (
    <Fold title="Margin" note={at ? <>At the saved price: <b className={at.margin.startsWith("-") ? "text-red-700" : "text-foreground"}>{formatMoney(at.margin)} ({formatNumber(at.margin_percent)}%)</b></> : "Save a price to see it"}>
      <Table>
        <TableHeader><TableRow><TableHead>For the whole bid</TableHead>{columns.map(([label]) => <TableHead key={label} className="text-right">{label}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {FIGURES.map(([key, label]) => (
            <TableRow key={key} className={key === "margin" || key === "cost" ? "font-medium" : undefined}>
              <TableCell>{label}</TableCell>
              {columns.map(([name, f]) => <TableCell key={name} className={`text-right tabular-nums ${key === "margin" && f?.margin.startsWith("-") ? "text-red-700" : ""}`}>{f ? <>{formatMoney(f[key])}{key === "margin" && ` (${formatNumber(f.margin_percent)}%)`}</> : <span className="text-muted-foreground italic">Not set</span>}</TableCell>)}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Fold>
  );
}

export function Auction({ id }: { id: string }) {
  const [step, setStep] = useState("");
  const sheet = useQuery({ queryKey: ["auction", id, step], queryFn: () => api<AuctionSheet>(`/bids/${id}/auction?step=${encodeURIComponent(step)}`), enabled: step !== "" });
  return (
    <Fold title="Reverse auction sheet" note="Each step down to your lowest total, with its margin">
      <div className="space-y-4 p-5">
        <p className="text-muted-foreground">A list to look at during an auction. The app never bids. A person does that on GeM.</p>
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setStep(read(new FormData(e.currentTarget), "step") ?? ""); }}>
          <Field name="step" label="Step in ₹" required {...moneyInput} />
          <Button type="submit" variant="outline">Show the sheet</Button>
        </form>
        {step && (sheet.isPending ? <Loading rows={3} /> : sheet.isError ? <ErrorState error={sheet.error} /> : (
          <>
            {sheet.data.missing.map((m) => <p key={m} className="text-amber-800">{sheet.data.steps.length ? m : `Needed first: ${m}`}</p>)}
            {sheet.data.steps.length > 0 && (
              <div className="max-h-96 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader><TableRow><TableHead className="text-right">Total, with GST</TableHead><TableHead className="text-right">Margin</TableHead><TableHead className="text-right">Margin %</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {sheet.data.steps.map((s) => (
                      <TableRow key={s.total} className={s.is_minimum ? "bg-rose-50 font-medium" : undefined}>
                        <TableCell className="text-right tabular-nums">{s.is_minimum && <span className="mr-2 text-rose-900">Stop here</span>}{formatMoney(s.total)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatMoney(s.margin)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(s.margin_percent)}%</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </>
        ))}
      </div>
    </Fold>
  );
}
