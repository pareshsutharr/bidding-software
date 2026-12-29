"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { toast } from "sonner";
import { Chip, ErrorState, FactGrid, Loading, Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import type { AlertStatus } from "@/lib/alerts";
import { api } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

export function Alerts() {
  const client = useQueryClient();
  const status = useQuery({ queryKey: ["alert-status"], queryFn: () => api<AlertStatus>("/alerts/status"), refetchInterval: 30_000 });
  const test = useMutation({
    mutationFn: () => api("/alerts/test", { method: "POST" }),
    onSuccess: () => {
      client.invalidateQueries();
      toast.success("The mail server took the test email. Check your inbox, and the spam folder.");
    },
  });
  if (status.isPending) return <Loading rows={3} />;
  if (status.isError) return <ErrorState error={status.error} retry={status.refetch} />;
  const s = status.data;
  const facts: [string, string | null][] = [["Mail server", s.server], ["Sent from", s.sender], ["Links open", s.app_url]];
  return (
    <div className="max-w-3xl space-y-5">
      <Section title="Alerts by email" action={<Chip dot tone={s.email_ready ? "green" : "amber"}>{s.email_ready ? "Set up" : "Not set up"}</Chip>}>
        {s.email_ready && <FactGrid inside className="border-b sm:grid-cols-3" facts={facts} />}
        <div className="space-y-3 p-5">
          <p>{s.email_ready ? "Email is set up. A test email shows whether it works." : "Email is not set up. Alerts are shown in the app only."}</p>
          {s.email_ready ? (
            <>
              <p className="text-muted-foreground">In the last 7 days: {formatNumber(s.sent)} sent, {formatNumber(s.waiting)} waiting, {formatNumber(s.failed)} failed.</p>
              <Button size="sm" disabled={test.isPending} onClick={() => test.mutate()}><Send aria-hidden />{test.isPending ? "Sending…" : "Send me a test email"}</Button>
              {test.isError && <ErrorState error={test.error} />}
            </>
          ) : (
            <ol className="list-decimal space-y-1 pl-5">
              <li>Get the outgoing mail (SMTP) details from your email provider. Many need an app password, not your normal one.</li>
              <li>Put SMTP_HOST, SMTP_PORT, SMTP_SECURITY, SMTP_USERNAME, SMTP_PASSWORD and EMAIL_FROM in the .env file. Never type the password here.</li>
              <li>Restart the app, then send yourself a test email from this page.</li>
            </ol>
          )}
        </div>
      </Section>
      {s.failures.length > 0 && (
        <Section title="Emails that failed">
          <ul className="divide-y">
            {s.failures.map((f, i) => <li key={i} className="px-5 py-3.5"><b>{f.person}</b> · {formatDateTime(f.at)}<p className="break-words text-red-800">{f.error}</p></li>)}
          </ul>
        </Section>
      )}
      <p className="text-muted-foreground">Each person chooses their own emails under their name, My alerts. Mock tenders are never emailed.</p>
    </div>
  );
}
