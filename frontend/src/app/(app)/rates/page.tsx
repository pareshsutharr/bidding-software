"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Empty, ErrorState, Loading, PageHeader, Section } from "@/components/common";
import { Field, moneyInput, read } from "@/components/field";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { CostSettings } from "@/lib/types";

export default function ChargesPage() {
  if (!useCan()("view_costs")) return <Empty href="/" action="Go to Home">Only managers can open this page.</Empty>;
  return (
    <>
      <PageHeader title="Company charges" description="The app uses these to work out the margin of every bid. Only managers see them." />
      <Charges />
    </>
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
    <Section title="Company charges" className="max-w-3xl" description="Type 0 where you have no such cost.">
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
