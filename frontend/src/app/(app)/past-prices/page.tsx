"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSpreadsheet, Plus, Trash2 } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Known, Loading, PageHeader } from "@/components/common";
import { Field, moneyInput, read, readText } from "@/components/field";
import { FileButton } from "@/components/files";
import { ImportSummary } from "@/components/import-result";
import { Pager } from "@/components/pager";
import { useCan } from "@/components/shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorText, upload } from "@/lib/api";
import { formatDate, formatMoney, formatNumber } from "@/lib/format";
import type { ImportResult, PastPage } from "@/lib/types";
import { cn } from "@/lib/utils";

const SIZE = 50;

export default function PastPricesScreen() {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const search = useDeferredValue(q);
  const prices = useQuery({
    queryKey: ["past-prices", search, page],
    queryFn: () => api<PastPage>(`/past-prices?q=${encodeURIComponent(search)}&page=${page}&page_size=${SIZE}`),
    placeholderData: keepPreviousData,
  });
  const load = useMutation({ mutationFn: ([file]: File[]) => upload<ImportResult>("/past-prices/import", [file]), onSettled: () => client.invalidateQueries() });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/past-prices/${id}`, { method: "DELETE" }),
    onSuccess: () => client.invalidateQueries(),
    onError: (e) => toast.error(errorText(e)),
  });
  return (
    <>
      <PageHeader title="Past Prices" description="Results of finished tenders: your rate and the lowest (L1) rate for one unit, both with GST. They help you set your own rate for similar items. Enter only results GeM has published.">
        {can && (
          <>
            <a href="/api/past-prices-template.csv" download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><FileSpreadsheet aria-hidden />Empty sheet (CSV)</a>
            <FileButton label="Import CSV or Excel" name="Choose a past prices file" accept=".csv,.xlsx" pending={load.isPending} onPick={(files) => load.mutate(files)} />
            <Button size="sm" onClick={() => setAdding(true)}><Plus aria-hidden />Add result</Button>
          </>
        )}
      </PageHeader>
      {load.isError && <div className="mb-3"><ErrorState error={load.error} /></div>}
      {load.data && <ImportSummary result={load.data} />}
      <Input className="mb-3 sm:max-w-80" aria-label="Search past prices" placeholder="Search by item, buyer, state or bid number" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
      {prices.isPending ? <Loading /> : prices.isError ? <ErrorState error={prices.error} retry={prices.refetch} /> : prices.data.total === 0 ? (
        <Empty>{search ? "No result fits this search." : "No past prices yet. Add the results of tenders that are finished."}</Empty>
      ) : (
        <>
          <div className="panel overflow-hidden">
            <Table>
              <TableHeader><TableRow><TableHead>Item</TableHead><TableHead>Buyer</TableHead><TableHead className="text-right">Quantity</TableHead><TableHead className="text-right">Our rate</TableHead><TableHead className="text-right">L1 rate</TableHead><TableHead>Date</TableHead>{can && <TableHead><span className="sr-only">Action</span></TableHead>}</TableRow></TableHeader>
              <TableBody>
                {prices.data.items.map((p) => (
                  <TableRow key={p.id}>
                    <TableCell className="min-w-48 whitespace-normal"><span className="font-medium">{p.item_name}</span><span className="block text-xs text-muted-foreground">{p.category}</span></TableCell>
                    <TableCell className="min-w-40 whitespace-normal"><Known value={[p.organisation, p.state].filter(Boolean).join(", ") || null} /><span className="block text-xs text-muted-foreground">{p.bid_number}</span></TableCell>
                    <TableCell className="text-right tabular-nums">{formatNumber(p.quantity)}</TableCell>
                    <TableCell className="text-right tabular-nums"><Known value={formatMoney(p.our_rate)} /></TableCell>
                    <TableCell className="text-right tabular-nums"><Known value={formatMoney(p.l1_rate)} /></TableCell>
                    <TableCell>{formatDate(p.decided_on)}</TableCell>
                    {can && <TableCell><Button size="icon-sm" variant="ghost" className="text-red-700" title="Remove" aria-label={`Remove ${p.item_name}`} disabled={remove.isPending} onClick={() => window.confirm(`Remove this result for "${p.item_name}"?`) && remove.mutate(p.id)}><Trash2 aria-hidden /></Button></TableCell>}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pager page={page} total={prices.data.total} size={SIZE} onPage={setPage} />
        </>
      )}
      {adding && <AddDialog onClose={() => setAdding(false)} />}
    </>
  );
}

function AddDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) =>
      api("/past-prices", {
        method: "POST",
        body: {
          ...Object.fromEntries(["item_name", "category", "organisation", "state", "bid_number", "decided_on"].map((k) => [k, readText(form, k)])),
          ...Object.fromEntries(["quantity", "our_rate", "l1_rate"].map((k) => [k, read(form, k)])),
        },
      }),
    onSuccess: () => { client.invalidateQueries(); toast.success("Result added."); onClose(); },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader><DialogTitle>Add result</DialogTitle><DialogDescription>Rates are for one unit, with GST. Give your rate, the L1 rate, or both.</DialogDescription></DialogHeader>
          <Field name="item_name" label="Item" required minLength={2} maxLength={300} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field name="quantity" label="Quantity" required inputMode="decimal" />
            <Field name="decided_on" label="Date of result" type="date" required />
            <Field name="our_rate" label="Our rate" {...moneyInput} />
            <Field name="l1_rate" label="L1 rate" {...moneyInput} />
            <Field name="organisation" label="Buyer" maxLength={300} />
            <Field name="state" label="State" maxLength={80} />
            <Field name="category" label="GeM category" maxLength={200} />
            <Field name="bid_number" label="Bid number" maxLength={60} />
          </div>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save result</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
