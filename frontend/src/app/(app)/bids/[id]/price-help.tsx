"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { selectClass } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";
import { formatDate, formatMoney, formatNumber, isMore, isSame } from "@/lib/format";
import type { FloorChoice, LinePriceHelp, PriceHelp } from "@/lib/types";
import { cn } from "@/lib/utils";
import { plainNumber } from "./costs";

// Only for managers. The server refuses this address to anyone else.
export const usePriceHelp = (id: number, enabled: boolean) => useQuery({ queryKey: ["price-help", String(id)], queryFn: () => api<PriceHelp>(`/bids/${id}/price-help`), enabled });

type Limits = { floor_rate?: string; ceiling_rate?: string };
type Props = { help: LinePriceHelp; all: PriceHelp; quantity: string | null; limits: Limits; fill: (limits: Limits) => void };

/** What the two price sheets say about one item. A press fills "Lowest" or "Highest"; the person can still change it. */
export function LineHelp(props: Props) {
  const { floor, ceiling } = props.help;
  if (!floor && !ceiling) return <p className="text-xs text-muted-foreground">Price database: not found for this item.</p>;
  return (
    <div role="group" aria-label="Price database" className="mt-2 max-w-2xl space-y-2.5 rounded-lg border bg-muted/40 p-3 text-xs">
      {props.all.floor && <Floor {...props} />}
      {props.all.ceiling && <Ceiling {...props} />}
    </div>
  );
}

const nameOf = (c: FloorChoice) => `${c.name}, ${c.facts}`;

function Floor({ help, all, quantity, limits, fill }: Props) {
  const f = help.floor;
  const [chosen, setChosen] = useState(f?.picked ?? null);
  if (!f) return <p className="text-muted-foreground">Floor price: not found.</p>;
  const row = f.choices.find((c) => c.id === chosen);
  const use = (id: number) => {
    setChosen(id || null);
    const rate = f.choices.find((c) => c.id === id)?.rate;
    if (rate) fill({ floor_rate: plainNumber(rate) });
  };
  const used = row?.rate && isSame(limits.floor_rate ?? "", row.rate);
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {f.picked === null ? (
          <label className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
            <span>Floor price:</span>
            <select className={cn(selectClass, "h-8 min-w-0 flex-1 basis-52 text-xs")} value={chosen ?? ""} onChange={(e) => use(Number(e.target.value))}>
              <option value="">Choose what fits ({f.choices.length})</option>
              {f.choices.map((c) => <option key={c.id} value={c.id}>{c.rate ? `${formatMoney(c.rate)}: ` : ""}{nameOf(c)}</option>)}
            </select>
          </label>
        ) : (
          <>
            <span>Floor price: {row?.rate && <b>{formatMoney(row.rate)}</b>} {row && nameOf(row)}</span>
            {row?.rate && !used && <Button type="button" size="xs" variant="outline" onClick={() => use(row.id)}>Use as lowest</Button>}
          </>
        )}
        {used && <span className="font-medium text-green-800">Filled in as lowest</span>}
      </div>
      {row?.rate && <p className="text-muted-foreground">For {row.slab} pieces, with GST{row.checked_on && `, checked ${formatDate(row.checked_on)}`}.</p>}
      {(row ?? f.choices[0]).rate === null && <p className="font-medium text-amber-800">{quantity ? `Your sheet has no price for ${formatNumber(quantity)} pieces.` : "The quantity is not known, so there is no price."}</p>}
      {(row ?? f.choices[0]).differs.length > 0 && <p className="font-medium text-amber-800">Not as the buyer asks: {(row ?? f.choices[0]).differs.join(", ")}.</p>}
      {f.unsure.length > 0 && <p className="text-amber-800">Your sheet does not mention: {f.unsure.join(", ")}.</p>}
      {row?.rate && row.extra_percent && <p className="text-muted-foreground">Not added: {formatNumber(row.extra_percent)}% extra. Your sheet says: “{row.extra_when}”.{all.guarantee && <b className="text-foreground"> This bid asks for a performance guarantee.</b>}</p>}
    </div>
  );
}

function Ceiling({ help, limits, fill }: Props) {
  const c = help.ceiling;
  if (!c) return <p className="text-muted-foreground">Ceiling price: not found.</p>;
  const lower = !!c.middle && isMore(limits.floor_rate ?? "", c.middle);
  const used = !!c.middle && isSame(limits.ceiling_rate ?? "", c.middle);
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <span>Ceiling price: {c.middle ? <><b>{formatMoney(c.middle)}</b> is the middle of {formatNumber(c.samples)} finished bids, most between {formatMoney(c.low)} and {formatMoney(c.high)}</> : <>only {c.samples} finished {c.samples === 1 ? "bid" : "bids"} found, too few for a price</>}</span>
        {c.middle && !lower && !used && <Button type="button" size="xs" variant="outline" onClick={() => fill({ ceiling_rate: plainNumber(c.middle) })}>Use as highest</Button>}
        {used && <span className="font-medium text-green-800">Filled in as highest</span>}
      </div>
      {lower && <p className="font-medium text-red-700">Similar bids were mostly won below your lowest price.</p>}
      {c.wide && <p className="text-amber-800">These prices lie far apart. Look at the list first.</p>}
      <details>
        <summary className="cursor-pointer text-muted-foreground">Show the bids ({c.same.join(", ")})</summary>
        <ul className="mt-1.5 max-h-80 divide-y overflow-y-auto rounded-lg border bg-card">
          {c.rows.map((p) => (
            <li key={p.id} className="flex flex-wrap justify-between gap-x-4 gap-y-0.5 px-3 py-2">
              <span className="min-w-0 flex-1 basis-56 break-words">{p.summary ?? p.category}<span className="block text-muted-foreground">{[p.bid_number, p.organisation, p.ended_on && formatDate(p.ended_on)].filter(Boolean).join(" · ")}</span></span>
              <span className="tabular-nums"><b>{formatMoney(p.rate)}</b> × {formatNumber(p.quantity)}</span>
            </li>
          ))}
          {c.samples > c.rows.length && <li className="px-3 py-2 text-muted-foreground">The newest {c.rows.length} of {formatNumber(c.samples)}.</li>}
        </ul>
      </details>
    </div>
  );
}

/** One line above the items: whether the sheets are there at all. */
export function HelpState({ help, error }: { help?: PriceHelp; error: unknown }) {
  if (error) return <p className="border-b px-5 py-3 text-red-700">The price database could not be opened: {errorText(error)}</p>;
  if (!help || (help.floor && help.ceiling)) return null;
  const missing = [!help.floor && "floor price", !help.ceiling && "ceiling price"].filter(Boolean).join(" and ");
  return <p className="border-b px-5 py-3 text-muted-foreground">The {missing} sheet is not connected. <Link href="/price-database" className="font-medium text-primary underline underline-offset-4">Connect it</Link></p>;
}
