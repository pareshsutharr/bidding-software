"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ErrorState, Loading, Section } from "@/components/common";
import { FileButton } from "@/components/files";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorText, upload } from "@/lib/api";
import type { Letterhead } from "@/lib/types";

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
    <Section title="Letterhead" className="max-w-3xl" description="Printed at the top of letters made for a bid. Letters are always unsigned: a person signs and stamps the printed copy.">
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
