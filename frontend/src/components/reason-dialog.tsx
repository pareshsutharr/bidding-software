"use client";

import { useState } from "react";
import { ErrorState } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  title: string;
  description?: string;
  required: boolean;
  pending: boolean;
  error?: unknown;
  onConfirm: (reason: string) => void;
  onClose: () => void;
};

/** Mount it to open it, so each use starts empty. */
export function ReasonDialog({ title, description, required, pending, error, onConfirm, onClose }: Props) {
  const [reason, setReason] = useState("");
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            onConfirm(reason.trim());
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            {description && <DialogDescription>{description}</DialogDescription>}
          </DialogHeader>
          <div className="space-y-1">
            <Label htmlFor="reason">{required ? "Reason" : "Comment (optional)"}</Label>
            <Textarea id="reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} rows={3} autoFocus />
          </div>
          {error != null && <ErrorState error={error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={pending || (required && !reason.trim())}>{title}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
