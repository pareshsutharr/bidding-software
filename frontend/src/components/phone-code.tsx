"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { ErrorState, Loading } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

type Status = { on_since: string | null; recovery_left: number; required: boolean };
type NewKey = { key: string; qr_size: number; qr_path: string };
type Step = "start" | "recovery-codes" | "off";

export function CodeInput({ id = "code", label = "6-digit code from your phone", recovery = false }: { id?: string; label?: string; recovery?: boolean }) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} name="code" inputMode={recovery ? "text" : "numeric"} autoComplete="one-time-code" required maxLength={40} autoFocus className="text-base tracking-widest" />
    </div>
  );
}

/** Set up, change or turn off the phone code. `onCodes` and `onFinished` tell a page that must keep it open. */
export function PhoneCode({ onCodes, onFinished }: { onCodes?: () => void; onFinished?: () => void }) {
  const client = useQueryClient();
  const [asking, setAsking] = useState<Step | null>(null);
  const [newKey, setNewKey] = useState<NewKey | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const status = useQuery({ queryKey: ["phone-code"], queryFn: () => api<Status>("/auth/phone-code") });

  const showCodes = (list: string[]) => {
    onCodes?.();
    setNewKey(null);
    setCodes(list);
  };
  const finish = () => {
    setCodes(null);
    for (const key of ["phone-code", "me", "users"]) client.invalidateQueries({ queryKey: [key] });
    onFinished?.();
  };

  if (codes) return <RecoveryCodes codes={codes} onDone={finish} />;
  if (newKey) return <Scan newKey={newKey} onCancel={() => setNewKey(null)} onDone={showCodes} />;
  if (status.isPending) return <Loading rows={3} />;
  if (status.isError) return <ErrorState error={status.error} retry={status.refetch} />;
  const { on_since, recovery_left, required } = status.data;
  return (
    <div className="space-y-4">
      {on_since ? (
        <>
          <p><span className="font-medium text-green-800">The phone code is on</span> since {formatDateTime(on_since)}.</p>
          <p className={recovery_left < 3 ? "text-amber-800" : undefined}>
            {recovery_left} of 8 recovery codes left.{recovery_left < 3 && " Make new ones, so that you can log in if you lose your phone."}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setAsking("start")}>Use a new phone</Button>
            <Button variant="outline" onClick={() => setAsking("recovery-codes")}>Make new recovery codes</Button>
            {!required && <Button variant="outline" onClick={() => setAsking("off")}>Turn off</Button>}
          </div>
          {required && <p className="text-muted-foreground">Your company asks for it, so it cannot be turned off.</p>}
        </>
      ) : (
        <>
          <p className="font-medium text-amber-800">The phone code is off. Your password alone opens your account.</p>
          <ol className="list-decimal space-y-1 pl-5">
            <li>Install an authenticator app on your phone, for example Google Authenticator or Microsoft Authenticator. They are free.</li>
            <li>Press the button below and scan the QR code with that app.</li>
            <li>From then on, you enter your password and the 6-digit code the app shows.</li>
          </ol>
          <Button onClick={() => setAsking("start")}>Set up the phone code</Button>
        </>
      )}
      <p className="text-muted-foreground">This code is for GeM Bids only. It is not the OTP from GeM: never enter that one here.</p>
      {asking && (
        <Prove
          step={asking}
          withCode={!!on_since}
          onClose={() => setAsking(null)}
          onDone={(result) => {
            setAsking(null);
            if ("key" in result) setNewKey(result);
            else if ("recovery_codes" in result) showCodes(result.recovery_codes);
            else {
              toast.success("The phone code is off.");
              finish();
            }
          }}
        />
      )}
    </div>
  );
}

const TITLES: Record<Step, string> = { start: "Set up the phone code", "recovery-codes": "Make new recovery codes", off: "Turn off the phone code" };

function Prove({ step, withCode, onClose, onDone }: { step: Step; withCode: boolean; onClose: () => void; onDone: (result: NewKey | { recovery_codes: string[] } | object) => void }) {
  const send = useMutation({
    mutationFn: (form: FormData) => api<NewKey | { recovery_codes: string[] } | object>(`/auth/phone-code/${step}`, { method: "POST", body: Object.fromEntries(form) }),
    onSuccess: onDone,
  });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(new FormData(e.currentTarget)); }}>
          <DialogHeader><DialogTitle>{TITLES[step]}</DialogTitle></DialogHeader>
          {step === "recovery-codes" && <p>The old recovery codes stop working.</p>}
          {step === "off" && <p>After this, your password alone opens your account.</p>}
          <div className="space-y-1">
            <Label htmlFor="proof-password">Your password for GeM Bids</Label>
            <Input id="proof-password" name="password" type="password" autoComplete="current-password" required autoFocus />
          </div>
          {withCode && (
            <div className="space-y-1">
              <Label htmlFor="proof-code">Code from your phone, or a recovery code</Label>
              <Input id="proof-code" name="code" autoComplete="one-time-code" required maxLength={40} />
            </div>
          )}
          {send.isError && <ErrorState error={send.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={send.isPending}>{step === "off" ? "Turn off" : "Continue"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Scan({ newKey, onCancel, onDone }: { newKey: NewKey; onCancel: () => void; onDone: (codes: string[]) => void }) {
  const confirm = useMutation({
    mutationFn: (form: FormData) => api<{ recovery_codes: string[] }>("/auth/phone-code/confirm", { method: "POST", body: Object.fromEntries(form) }),
    onSuccess: (r) => onDone(r.recovery_codes),
  });
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); confirm.mutate(new FormData(e.currentTarget)); }}>
      <p>In the authenticator app, add an account and scan this:</p>
      {/* The white edge is part of a QR code: without it many phones cannot read it. */}
      <svg role="img" aria-label="QR code for the authenticator app" viewBox={`-4 -4 ${newKey.qr_size + 8} ${newKey.qr_size + 8}`} shapeRendering="crispEdges" className="size-56 rounded-xl border bg-white">
        <path d={newKey.qr_path} fill="black" />
      </svg>
      <div>
        <p>Cannot scan it? Type this key in the app instead:</p>
        <p className="font-mono break-all select-all" data-testid="phone-key">{newKey.key.match(/.{1,4}/g)!.join(" ")}</p>
      </div>
      <div className="max-w-xs"><CodeInput label="Now enter the 6-digit code the app shows" /></div>
      {confirm.isError && <ErrorState error={confirm.error} />}
      <div className="flex gap-2">
        <Button type="submit" disabled={confirm.isPending}>Turn on</Button>
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      toast.success("Copied.");
    } catch {
      toast.error("The browser did not allow copying. Write the codes down.");
    }
  };
  return (
    <section aria-label="Recovery codes" className="space-y-4">
      <h2 className="font-medium">Save these recovery codes now</h2>
      <p>If you lose your phone, each of them lets you log in once. They are not shown again. Keep them where only you can find them, not on the same phone.</p>
      <ul className="grid max-w-md gap-1 rounded-xl border bg-muted/40 p-4 font-mono sm:grid-cols-2">
        {codes.map((c) => <li key={c}>{c}</li>)}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={copy}>Copy</Button>
        <Button onClick={onDone}>I have saved them</Button>
      </div>
    </section>
  );
}
