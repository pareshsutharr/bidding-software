"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Keyboard, Plus, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ErrorState } from "@/components/common";
import { FetchBids } from "@/components/gem-bids";
import { useCan } from "@/components/me";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { fromIstInput } from "@/lib/format";
import type { BidDetail } from "@/lib/types";

const TEXT: [string, string][] = [["title", "Items"], ["organisation", "Buyer organisation"], ["ministry", "Ministry"], ["state", "Delivery state"]];

/** The ways a new bid comes in. */
export function AddBids() {
  const can = useCan();
  const [adding, setAdding] = useState(false);
  if (!can("work_bids")) return null;
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger render={<Button variant="outline" />}><Plus aria-hidden />Add a bid<ChevronDown aria-hidden /></DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-60">
          <DropdownMenuItem render={<Link href="/uploads" />}><Upload />Upload a PDF or a list</DropdownMenuItem>
          <DropdownMenuItem onClick={() => setAdding(true)}><Keyboard />Type it in</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <FetchBids />
      {adding && <AddBid onClose={() => setAdding(false)} />}
    </>
  );
}

function AddBid({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const router = useRouter();
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const text = (name: string) => String(form.get(name) ?? "").trim() || null;
      const body: Record<string, string | null> = { bid_number: text("bid_number"), quantity: text("quantity"), emd_amount: text("emd_amount"), closes_at: fromIstInput(text("closes_at") ?? "") };
      for (const [name] of TEXT) body[name] = text(name);
      return api<BidDetail>("/bids", { method: "POST", body });
    },
    onSuccess: (bid) => {
      client.invalidateQueries();
      router.push(`/bids/${bid.id}`);
    },
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader><DialogTitle>Add bid</DialogTitle></DialogHeader>
          <div className="space-y-1"><Label htmlFor="bid_number">Bid number</Label><Input id="bid_number" name="bid_number" placeholder="GEM/2026/B/1234567" required /></div>
          {TEXT.map(([name, label]) => <div key={name} className="space-y-1"><Label htmlFor={name}>{label}</Label><Input id={name} name={name} /></div>)}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1"><Label htmlFor="quantity">Quantity</Label><Input id="quantity" name="quantity" inputMode="decimal" /></div>
            <div className="space-y-1"><Label htmlFor="emd_amount">EMD (₹)</Label><Input id="emd_amount" name="emd_amount" inputMode="decimal" /></div>
          </div>
          <div className="space-y-1"><Label htmlFor="closes_at">Closing time (IST)</Label><Input id="closes_at" name="closes_at" type="datetime-local" /></div>
          <p className="text-xs text-muted-foreground">Leave a box empty if you do not know the value.</p>
          {save.isError && <ErrorState error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Add bid</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
