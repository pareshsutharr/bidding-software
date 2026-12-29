"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Armchair, FileSpreadsheet, Pencil, Plus, Trash2 } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, PageHeader } from "@/components/common";
import { Field, moneyInput, read, readText } from "@/components/field";
import { FileButton } from "@/components/files";
import { ImportSummary } from "@/components/import-result";
import { Pager } from "@/components/pager";
import { useCan } from "@/components/shell";
import { readSpecs, SpecList, SpecsField } from "@/components/specs";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { api, errorText, upload } from "@/lib/api";
import { formatMoney, formatNumber } from "@/lib/format";
import type { CatalogueItem, CataloguePage, ImportResult } from "@/lib/types";
import { cn } from "@/lib/utils";

const SIZE = 50;

export default function CatalogueScreen() {
  const can = useCan();
  const client = useQueryClient();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<CatalogueItem | "new" | null>(null);
  const search = useDeferredValue(q);
  const items = useQuery({
    queryKey: ["catalogue", search, page],
    queryFn: () => api<CataloguePage>(`/catalogue?q=${encodeURIComponent(search)}&page=${page}&page_size=${SIZE}`),
    placeholderData: keepPreviousData,
  });
  const costs = useQuery({ queryKey: ["catalogue-costs"], queryFn: () => api<Record<string, string>>("/catalogue-costs"), enabled: can("view_costs") });
  const load = useMutation({ mutationFn: ([file]: File[]) => upload<ImportResult>("/catalogue/import", [file]), onSettled: () => client.invalidateQueries() });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/catalogue/${id}`, { method: "DELETE" }),
    onSuccess: () => client.invalidateQueries(),
    onError: (e) => toast.error(errorText(e)),
  });
  return (
    <>
      <PageHeader title="Catalogue" description={`The products you sell. The more specifications you enter, the better the app can compare them with a tender. In a file, every extra column is read as a specification${can("view_costs") ? ", and a “Purchase price” column is seen by managers only" : ""}.`}>
        {can("work_bids") && (
          <>
            <a href="/api/catalogue-template.csv" download className={cn(buttonVariants({ size: "sm", variant: "outline" }))}><FileSpreadsheet aria-hidden />Empty sheet (CSV)</a>
            <FileButton label="Import CSV or Excel" name="Choose a catalogue file" accept=".csv,.xlsx" pending={load.isPending} onPick={(files) => load.mutate(files)} />
            <Button size="sm" onClick={() => setEditing("new")}><Plus aria-hidden />Add product</Button>
          </>
        )}
      </PageHeader>
      {load.isError && <div className="mb-3"><ErrorState error={load.error} /></div>}
      {load.data && <ImportSummary result={load.data} />}
      <Input className="mb-3 sm:max-w-80" aria-label="Search the catalogue" placeholder="Search by name, code, brand or model" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
      {items.isPending ? <Loading /> : items.isError ? <ErrorState error={items.error} retry={items.refetch} /> : items.data.in_catalogue === 0 ? (
        <Empty icon={Armchair}>No products yet. Import your list, or add one product at a time.</Empty>
      ) : items.data.total === 0 ? <Empty>No product fits this search.</Empty> : (
        <>
          <p className="mb-2 text-muted-foreground">{formatNumber(items.data.total)} {items.data.total === 1 ? "product" : "products"}</p>
          <ul className="panel divide-y overflow-hidden">
            {items.data.items.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3.5">
                <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><Armchair className="size-4.5" /></span>
                <div className="min-w-0 flex-1 basis-72">
                  <p className="font-medium break-words">{i.name}</p>
                  <p className="text-xs text-muted-foreground">{[`Code ${i.code}`, i.brand, i.model, i.category, i.gem_id && `GeM ID ${i.gem_id}`, i.gst_percent ? `GST ${formatNumber(i.gst_percent)}%` : "GST not entered"].filter(Boolean).join(" · ")}</p>
                  <SpecList specs={i.specs} />
                </div>
                {can("view_costs") && costs.isSuccess && <p className="text-right"><span className="block text-xs text-muted-foreground">Purchase price, without GST</span>{costs.data[i.id] ? formatMoney(costs.data[i.id]) : <span className="text-muted-foreground italic">Not entered</span>}</p>}
                {can("work_bids") && (
                  <div className="flex gap-1">
                    <Button size="icon-sm" variant="ghost" title="Edit" aria-label={`Edit ${i.name}`} onClick={() => setEditing(i)}><Pencil aria-hidden /></Button>
                    <Button size="icon-sm" variant="ghost" className="text-red-700" title="Remove" aria-label={`Remove ${i.name}`} disabled={remove.isPending} onClick={() => window.confirm(`Remove "${i.name}"? Open tenders that use it will need another product.`) && remove.mutate(i.id)}><Trash2 aria-hidden /></Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
          <Pager page={page} total={items.data.total} size={SIZE} onPage={setPage} />
        </>
      )}
      {editing && (!can("view_costs") || costs.isSuccess) && <ItemDialog item={editing === "new" ? null : editing} purchase={editing === "new" ? "" : (costs.data?.[editing.id] ?? "")} onClose={() => setEditing(null)} />}
    </>
  );
}

function ItemDialog({ item, purchase, onClose }: { item: CatalogueItem | null; purchase: string; onClose: () => void }) {
  const costly = useCan()("view_costs");
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: async (form: FormData) => {
      const body = {
        ...Object.fromEntries(["code", "name", "category", "brand", "model", "gem_id", "unit"].map((k) => [k, readText(form, k)])),
        gst_percent: read(form, "gst_percent"),
        specs: readSpecs(String(form.get("specs"))),
      };
      const saved = await api<CatalogueItem>(item ? `/catalogue/${item.id}` : "/catalogue", { method: item ? "PUT" : "POST", body });
      if (costly && (read(form, "purchase") ?? "") !== purchase) await api(`/catalogue/${saved.id}/cost`, { method: "PUT", body: { purchase: read(form, "purchase") } });
    },
    onSettled: () => client.invalidateQueries(),
    onSuccess: () => { toast.success("Product saved."); onClose(); },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader>
            <DialogTitle>{item ? "Edit product" : "Add product"}</DialogTitle>
            {item && <DialogDescription>If you change what the product is, open tenders that use it must confirm it again.</DialogDescription>}
          </DialogHeader>
          <Field name="name" label="Name" defaultValue={item?.name} required minLength={2} maxLength={300} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field name="code" label="Our code" defaultValue={item?.code} required maxLength={60} />
            <Field name="gem_id" label="GeM catalogue ID" defaultValue={item?.gem_id ?? ""} maxLength={120} />
            <Field name="brand" label="Brand" defaultValue={item?.brand ?? ""} maxLength={120} />
            <Field name="model" label="Model" defaultValue={item?.model ?? ""} maxLength={120} />
            <Field name="category" label="GeM category" defaultValue={item?.category ?? ""} maxLength={200} />
            <Field name="unit" label="Unit" defaultValue={item?.unit ?? ""} maxLength={30} placeholder="Nos" />
            <Field name="gst_percent" label="GST %" defaultValue={item?.gst_percent ? formatNumber(item.gst_percent) : ""} inputMode="decimal" pattern="[0-9]{1,3}([.][0-9]{1,2})?" title="A number such as 18" placeholder="18" />
            {costly && <Field name="purchase" label="Purchase price, without GST" defaultValue={purchase} {...moneyInput} hint="Only managers see this." />}
          </div>
          <SpecsField specs={item?.specs ?? []} hint="One on each line, written as Name: value." />
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save product</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
