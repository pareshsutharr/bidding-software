"use client";

import { useMutation } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { ErrorState } from "@/components/common";
import { CodeInput } from "@/components/phone-code";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { safeNext } from "@/lib/safe-next";

type Login = { email: string; password: string };

export function LoginForm() {
  const next = useSearchParams().get("next");
  const [first, setFirst] = useState<Login | null>(null); // right, and now the code is needed
  const [recovery, setRecovery] = useState(false);
  const login = useMutation({
    mutationFn: (body: Login & { code?: string }) => api<{ code_needed: boolean }>("/auth/login", { method: "POST", body }),
    onSuccess: ({ code_needed }, { email, password }) => {
      if (code_needed) setFirst({ email, password });
      // A full page load, so nothing cached for a previous user remains.
      else window.location.assign(safeNext(next, window.location.origin));
    },
  });
  const entered = login.isSuccess && !login.data.code_needed;
  const button = (text: string) => (
    <Button type="submit" className="h-10 w-full" disabled={login.isPending || entered}>
      {login.isPending || entered ? "Logging in…" : text}
    </Button>
  );

  if (first) {
    return (
      <form
        key={String(recovery)}
        method="post"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          login.mutate({ ...first, code: String(new FormData(e.currentTarget).get("code")) });
        }}
      >
        <p>{recovery ? "Each recovery code works once." : "Open the authenticator app on your phone. This is not the OTP from GeM."}</p>
        <CodeInput label={recovery ? "Recovery code" : undefined} recovery={recovery} />
        {login.isError && <ErrorState error={login.error} />}
        {button("Log in")}
        <div className="flex flex-wrap justify-between gap-2">
          <Button type="button" variant="link" className="h-auto p-0" onClick={() => { login.reset(); setRecovery(!recovery); }}>
            {recovery ? "Use the code from my phone" : "I do not have my phone"}
          </Button>
          <Button type="button" variant="link" className="h-auto p-0" onClick={() => { login.reset(); setRecovery(false); setFirst(null); }}>Back</Button>
        </div>
        {recovery && <p className="text-muted-foreground">No recovery code either? An admin can turn off your phone code under Settings, People.</p>}
      </form>
    );
  }
  return (
    <form
      method="post"
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        login.mutate({ email: String(form.get("email")), password: String(form.get("password")) });
      }}
    >
      <div className="space-y-1.5">
        <Label htmlFor="email">Email</Label>
        <Input id="email" name="email" type="email" autoComplete="username" required autoFocus />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="password">Password</Label>
        <Input id="password" name="password" type="password" autoComplete="current-password" required />
      </div>
      {login.isError && <ErrorState error={login.error} />}
      {button("Log in")}
    </form>
  );
}
