"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { toast } from "sonner";
import { Deadline, Empty, ErrorState, Loading, MockBadge, PageHeader, Section, StatusBadge } from "@/components/common";
import { Field, moneyInput, read } from "@/components/field";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { formatMoney } from "@/lib/format";
import type { CostSettings, RateRow } from "@/lib/types";

function nextStep(r: RateRow): string {
  if (r.decision === "approved") return "Rate approved";
  if (!r.catalogue_ready) return "Catalogue match is not complete";
  if (r.decision === "rejected") return "New rates are needed";
  if (r.version_no === null) return "Rates not proposed yet";
  if (r.status === "PREPARING") return r.documents_ready ? "Send for rate approval" : "Documents are not complete";
  return "Waiting for the manager";
}

export default function RatesScreen() {
  const costly = useCan()("view_costs");
  return (
    <>
      <PageHeader title="Rates" description="Tenders that need a rate, and what has to happen next for each of them." />
      {costly ? (
        <Tabs defaultValue="tenders">
          <TabsList><TabsTrigger value="tenders">Tenders</TabsTrigger><TabsTrigger value="charges">Company charges</TabsTrigger></TabsList>
          <TabsContent value="tenders" className="pt-2"><Tenders /></TabsContent>
          <TabsContent value="charges" className="pt-2"><Charges /></TabsContent>
        </Tabs>
      ) : <Tenders />}
    </>
  );
}

function Tenders() {
  const rates = useQuery({ queryKey: ["rates"], queryFn: () => api<RateRow[]>("/rates") });
  if (rates.isPending) return <Loading />;
  if (rates.isError) return <ErrorState error={rates.error} retry={rates.refetch} />;
  if (rates.data.length === 0) return <Empty href="/my-tenders" action="Open My Tenders">No tender is being prepared. A tender comes here after a manager approves it.</Empty>;
  return (
    <ul className="panel divide-y overflow-hidden">
      {rates.data.map((r) => (
        <li key={r.bid_id} className="grid gap-x-5 gap-y-1.5 px-5 py-4 md:grid-cols-[minmax(0,1fr)_11.5rem_13rem_11rem] md:items-center">
          <div className="min-w-0">
            <Link href={`/bids/${r.bid_id}?tab=rate`} className="font-medium hover:text-primary hover:underline">{r.title ?? "Item not known"}</Link>
            <p className="text-xs text-muted-foreground">{r.bid_number} {r.is_mock && <MockBadge />} {r.organisation && `· ${r.organisation}`}</p>
          </div>
          <span><StatusBadge status={r.status} /></span>
          <p><span className="block font-medium tabular-nums">{r.total ? `${formatMoney(r.total)} (version ${r.version_no})` : "No rate yet"}</span><span className="text-xs text-muted-foreground">{nextStep(r)}</span></p>
          <Deadline at={r.closes_at} />
        </li>
      ))}
    </ul>
  );
}

const CHARGES: [keyof CostSettings, string, string][] = [
  ["overhead_percent", "Overhead %", "Office, salary and other running costs, as a share of the cost of goods."],
  ["finance_percent", "Finance cost % a year", "What money costs you, for example your bank's loan rate."],
  ["emd_days", "Days the EMD is held", "From payment until the buyer usually returns it."],
  ["epbg_days", "Days the ePBG is held", "Delivery time plus the guarantee period."],
  ["portal_percent", "GeM charge %", "As a share of the order value with GST. Check GeM's current rate."],
  ["portal_free_up_to", "No GeM charge up to (₹)", "Leave empty if there is no free limit."],
  ["portal_maximum", "Highest GeM charge (₹)", "Leave empty if there is no maximum."],
];

function Charges() {
  const settings = useQuery({ queryKey: ["cost-settings"], queryFn: () => api<CostSettings>("/cost-settings") });
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (form: FormData) => api<CostSettings>("/cost-settings", { method: "PUT", body: Object.fromEntries(CHARGES.map(([key]) => [key, read(form, key)])) }),
    onSuccess: () => { client.invalidateQueries(); toast.success("Charges saved."); },
  });
  if (settings.isPending) return <Loading />;
  if (settings.isError) return <ErrorState error={settings.error} retry={settings.refetch} />;
  return (
    <Section title="Company charges" className="max-w-3xl" description="Used to work out the margin of every tender. Only managers see them. Nothing is filled in for you: a margin is shown only after you enter these. Type 0 where you have no such cost.">
    <form className="space-y-4 p-5" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
      <div className="grid gap-4 sm:grid-cols-2">
        {CHARGES.map(([key, label, hint]) => {
          const value = settings.data[key];
          const days = key.endsWith("_days");
          return <Field key={key} name={key} label={label} hint={hint} defaultValue={value === null ? "" : String(value).replace(/\.0+$/, "")} {...moneyInput} pattern={days ? "[0-9]+" : key.endsWith("percent") ? "[0-9]{1,3}([.][0-9]{1,3})?" : moneyInput.pattern} title={days ? "A whole number of days" : moneyInput.title} />;
        })}
      </div>
      {save.isError && <ErrorState error={save.error} />}
      <Button type="submit" disabled={save.isPending}>Save charges</Button>
    </form>
    </Section>
  );
}
