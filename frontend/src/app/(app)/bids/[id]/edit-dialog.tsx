"use client";

import { useMutation } from "@tanstack/react-query";
import { toast } from "sonner";
import { ErrorState, selectClass } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { fromIstInput, toIstInput } from "@/lib/format";
import type { BidDetail } from "@/lib/types";

type Field = { name: keyof BidDetail; label: string; type?: "number" | "datetime"; step?: string; options?: [string, string][] };
const FIELDS: Field[] = [
  { name: "title", label: "Item" },
  { name: "category", label: "Category" },
  { name: "ministry", label: "Ministry" },
  { name: "department", label: "Department" },
  { name: "organisation", label: "Organisation" },
  { name: "state", label: "State" },
  { name: "city", label: "City" },
  { name: "quantity", label: "Quantity", type: "number", step: "0.001" },
  { name: "estimated_value", label: "Estimated value (₹)", type: "number", step: "0.01" },
  { name: "emd_amount", label: "EMD (₹)", type: "number", step: "0.01" },
  { name: "bid_type", label: "Bid type", options: [["product", "Product"], ["service", "Service"], ["boq", "BOQ"]] },
  { name: "reverse_auction", label: "Reverse auction", options: [["true", "Yes"], ["false", "No"]] },
  { name: "published_at", label: "Published (IST)", type: "datetime" },
  { name: "closes_at", label: "Closing time (IST)", type: "datetime" },
];

const initial = (bid: BidDetail, f: Field) => {
  const value = bid[f.name];
  if (f.type === "datetime") return toIstInput(value as string | null);
  if (f.type === "number" && typeof value === "string") return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
  return value === null ? "" : String(value);
};

export function EditDialog({ bid, onClose, onSaved }: { bid: BidDetail; onClose: () => void; onSaved: (bid: BidDetail) => void }) {
  const save = useMutation({
    mutationFn: (form: FormData) => {
      // Send only what was changed, so an untouched field can never be overwritten.
      const body: Record<string, unknown> = { from_version: bid.version_no, reason: form.get("reason") };
      for (const f of FIELDS) {
        const text = String(form.get(f.name) ?? "").trim();
        if (text === initial(bid, f)) continue;
        body[f.name] = !text ? null : f.type === "datetime" ? fromIstInput(text) : f.name === "reverse_auction" ? text === "true" : text;
      }
      return api<BidDetail>(`/bids/${bid.id}`, { method: "PATCH", body });
    },
    onSuccess: (data) => {
      onSaved(data);
      toast.success(data.version_no === bid.version_no ? "Nothing was changed." : `Saved as version ${data.version_no}.`);
      if (data.status !== bid.status) toast.warning("This was a material change, so the bid needs approval again.");
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader>
            <DialogTitle>Edit details</DialogTitle>
            <DialogDescription>Leave a field empty if it is not known. The previous values are kept as a version.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 sm:grid-cols-2">
            {FIELDS.map((f) => (
              <div key={f.name} className="space-y-1">
                <Label htmlFor={f.name}>{f.label}</Label>
                {f.options ? (
                  <select id={f.name} name={f.name} defaultValue={initial(bid, f)} className={`${selectClass} w-full`}>
                    <option value="">Not known</option>
                    {f.options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                  </select>
                ) : (
                  <Input id={f.name} name={f.name} defaultValue={initial(bid, f)} type={f.type === "datetime" ? "datetime-local" : (f.type ?? "text")} step={f.step} min={f.type === "number" ? 0 : undefined} />
                )}
              </div>
            ))}
          </div>
          <div className="space-y-1">
            <Label htmlFor="edit-reason">Reason for the change</Label>
            <Input id="edit-reason" name="reason" required minLength={3} maxLength={2000} placeholder="For example: corrigendum 1" />
          </div>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
