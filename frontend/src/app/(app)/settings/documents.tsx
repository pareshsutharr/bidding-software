"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Chip, ErrorState, FactGrid, Loading, Section } from "@/components/common";
import { FileButton } from "@/components/files";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText, upload } from "@/lib/api";
import { formatDollars, formatNumber } from "@/lib/format";
import type { Letterhead, ReaderStatus } from "@/lib/types";

const FIELDS: [Exclude<keyof Letterhead, "has_logo">, string, number][] = [["name", "Company name", 200], ["address", "Address", 500], ["contact", "Phone, email or website", 300], ["gstin", "GSTIN", 20]];

export function LetterheadForm() {
  const client = useQueryClient();
  const head = useQuery({ queryKey: ["letterhead"], queryFn: () => api<Letterhead | null>("/letterhead") });
  const done = (text: string) => ({ onSuccess: () => { client.invalidateQueries(); toast.success(text); } });
  const save = useMutation({ mutationFn: (form: FormData) => api("/letterhead", { method: "PUT", body: Object.fromEntries(form) }), ...done("Letterhead saved.") });
  const logo = useMutation({ mutationFn: (files: File[]) => upload("/letterhead/logo", files), ...done("Logo saved."), onError: (e) => toast.error(errorText(e)) });
  const remove = useMutation({ mutationFn: () => api("/letterhead/logo", { method: "DELETE" }), ...done("Logo removed."), onError: (e) => toast.error(errorText(e)) });
  if (head.isPending) return <Loading rows={4} />;
  if (head.isError) return <ErrorState error={head.error} retry={head.refetch} />;
  return (
    <Section title="Letterhead" className="max-w-3xl" description="Printed at the top of letters made for a tender. Letters are always unsigned: a person signs and stamps the printed copy.">
      <form className="space-y-4 p-5" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
        {FIELDS.map(([name, label, max]) => <div key={name} className="space-y-1"><Label htmlFor={`head-${name}`}>{label}</Label><Input id={`head-${name}`} name={name} defaultValue={head.data?.[name] ?? ""} maxLength={max} required={name === "name"} /></div>)}
        {save.isError && <ErrorState error={save.error} />}
        <Button type="submit" disabled={save.isPending}>Save letterhead</Button>
      </form>
      <div className="flex flex-wrap items-center gap-3 border-t px-5 py-4">
        <span>Logo: {head.data?.has_logo ? "saved" : "none"}</span>
        {head.data ? <FileButton label={head.data.has_logo ? "Change logo" : "Add logo"} name="Logo file" accept=".jpg,.jpeg,.png" pending={logo.isPending} onPick={(files) => logo.mutate(files)} /> : <span className="text-muted-foreground">Save the company name first.</span>}
        {head.data?.has_logo && <Button size="sm" variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate()}>Remove logo</Button>}
      </div>
    </Section>
  );
}

export function Reader() {
  const status = useQuery({ queryKey: ["reader"], queryFn: () => api<ReaderStatus>("/reader") });
  if (status.isPending) return <Loading rows={3} />;
  if (status.isError) return <ErrorState error={status.error} retry={status.refetch} />;
  const s = status.data;
  return (
    <Section title="AI reader" className="max-w-3xl" action={<Chip dot tone={!s.ready ? "amber" : "green"}>{!s.ready ? "Not set up" : s.is_mock ? "Test reader" : "Key is set"}</Chip>}>
      <FactGrid inside className="border-b sm:grid-cols-3" facts={[["Model", s.is_mock ? "None (test reader)" : s.model], ["Readings today", `${formatNumber(s.today)} of ${formatNumber(s.limit)}`], ["This month", `${formatNumber(s.month_reads)} readings, about ${formatDollars(s.month_cost_usd)}`]]} />
      <div className="space-y-3 p-5">
      <p>{!s.ready ? "Not set up. Put ANTHROPIC_API_KEY in the .env file and restart the app." : s.is_mock ? "Test reader is on. It is invented and does not use Claude." : "A Claude key is set. The first reading shows whether the key works."}</p>
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
        <li>Every bid PDF from GeM is read by the app itself, at no cost. AI reads one only when someone asks for it.</li>
        <li>Only that bid PDF is sent to Anthropic, which keeps it for 30 days. Your company documents are never sent.</li>
        <li>The cost is worked out from the text used. Your Anthropic bill is the exact figure.</li>
        <li>Change the daily limit with AI_READS_PER_DAY in the .env file.</li>
      </ul>
      </div>
    </Section>
  );
}
