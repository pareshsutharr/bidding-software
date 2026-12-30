"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Chip, ErrorState, Loading, PageHeader, Section, selectClass } from "@/components/common";
import { readList } from "@/components/field";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { Profile, Scoring } from "@/lib/types";

const RULES: [keyof Scoring["weights"], string, string][] = [
  ["keyword", "Keyword match", "An active keyword matches the items"],
  ["category", "Product category", "How many of the items are our product lines: half of them earns half the points"],
  ["location", "Location", "Delivery is in a state we serve"],
  ["turnover", "Minimum turnover", "Our turnover meets the bid's minimum"],
  ["experience", "Past experience", "Our years of experience meet the bid's minimum"],
  ["eligibility", "OEM authorisation", "Not asked for, or we have it"],
  ["delivery", "Delivery time", "The bid allows at least the days we need"],
  ["emd", "EMD amount", "No EMD, MSE exemption, or within our limit"],
];
const NUMBERS: [keyof Profile, string, string][] = [
  ["yearly_turnover", "Yearly turnover (₹)", "0.01"],
  ["experience_years", "Years of experience", "1"],
  ["max_emd", "Largest EMD we accept (₹)", "0.01"],
  ["min_delivery_days", "Days we need to deliver", "1"],
];
const CHOICES: [keyof Profile, string][] = [["has_oem_authorisation", "We have OEM authorisation"], ["is_mse", "We are a registered MSE"]];

export default function ScoringPage() {
  return (
    <>
      <PageHeader title="Company profile and scoring" description="The app gives every bid a score from 0 to 100, so that the best ones come first." />
      <Criteria />
    </>
  );
}

function Criteria() {
  const scoring = useQuery({ queryKey: ["scoring"], queryFn: () => api<Scoring>("/scoring") });
  if (scoring.isPending) return <Loading />;
  if (scoring.isError) return <ErrorState error={scoring.error} retry={scoring.refetch} />;
  return <CriteriaForm data={scoring.data} />;
}

function CriteriaForm({ data }: { data: Scoring }) {
  const client = useQueryClient();
  const can = useCan();
  const [weights, setWeights] = useState(data.weights);
  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const profile: Record<string, unknown> = { product_lines: readList(form.get("product_lines")), states: readList(form.get("states")) };
      // Money stays as text, so no precision is lost.
      for (const [name] of NUMBERS) profile[name] = form.get(name) || null;
      for (const [name] of CHOICES) profile[name] = form.get(name) === "" ? null : form.get(name) === "yes";
      return api<Scoring>("/scoring", { method: "PUT", body: { profile, weights } });
    },
    onSuccess: (saved) => { client.setQueryData(["scoring"], saved); client.invalidateQueries({ queryKey: ["keywords"] }); toast.success("Saved. Scores are being updated."); },
  });
  const p = data.profile;
  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
      <fieldset disabled={!can("manage_settings") || save.isPending} className="space-y-5">
        <Section title="Company profile" description={<>Used by the rules below. Leave a box empty if you are not sure: the rule will say “Needs info”.{!can("manage_settings") && " Only an admin can change this."}</>}>
          <div className="grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1 sm:col-span-2"><Label htmlFor="product_lines">Product lines (separated by commas)</Label><Textarea id="product_lines" name="product_lines" defaultValue={p.product_lines.join(", ")} placeholder="sofa, chair, table, almirah" /></div>
            <div className="space-y-1 sm:col-span-2"><Label htmlFor="states">States we serve (separated by commas)</Label><Textarea id="states" name="states" defaultValue={p.states.join(", ")} placeholder="Gujarat, Rajasthan" /></div>
            {NUMBERS.map(([name, label, step]) => <div key={name} className="space-y-1"><Label htmlFor={name}>{label}</Label><Input id={name} name={name} type="number" min={0} step={step} defaultValue={(p[name] as string | number | null) ?? ""} /></div>)}
            {CHOICES.map(([name, label]) => <div key={name} className="space-y-1"><Label htmlFor={name}>{label}</Label><select id={name} name={name} className={`${selectClass} w-full`} defaultValue={p[name] === null ? "" : p[name] ? "yes" : "no"}><option value="">Not entered</option><option value="yes">Yes</option><option value="no">No</option></select></div>)}
          </div>
        </Section>
        <Section title="Scoring criteria" description="High is 80 or more. Medium is 50 to 79. Low is under 50." action={<Chip dot tone={total === 100 ? "green" : "red"}>{total} of 100 points</Chip>}>
          <ul className="divide-y">
            {RULES.map(([key, name, what]) => (
              <li key={key} className="flex items-center gap-3 px-5 py-3.5">
                <span className="min-w-0 flex-1"><span className="block font-medium">{name}</span><span className="text-xs text-muted-foreground">{what}</span></span>
                <span aria-hidden className="h-1.5 w-32 overflow-hidden rounded-full bg-muted max-sm:hidden"><span className="block h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Math.max(0, weights[key]))}%` }} /></span>
                <Input aria-label={`Points for ${name}`} className="w-20" type="number" min={0} max={100} required value={weights[key]} onChange={(e) => setWeights({ ...weights, [key]: Number(e.target.value) })} />
              </li>
            ))}
          </ul>
          {(save.isError || can("manage_settings")) && (
            <div className="space-y-3 border-t px-5 py-4">
              {save.isError && <ErrorState error={save.error} />}
              {can("manage_settings") && <Button type="submit" disabled={total !== 100}>Save profile and criteria</Button>}
            </div>
          )}
        </Section>
      </fieldset>
    </form>
  );
}
