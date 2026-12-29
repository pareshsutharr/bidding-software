"use client";

import { useQuery } from "@tanstack/react-query";
import { Chip, Empty, ErrorState, Loading, Section } from "@/components/common";
import { api } from "@/lib/api";
import { formatDateTime, formatNumber, formatSize } from "@/lib/format";
import type { BackupReport, BackupStatus } from "@/lib/types";

const details = (r: BackupReport) =>
  r.ok ? `${r.filename}, ${formatSize(r.size_bytes ?? 0)}, ${formatNumber(r.new_files ?? 0)} new files` : r.message;

/** What is wrong is said by the warning at the top of every page (shell.tsx). */
export function Backups() {
  const status = useQuery({ queryKey: ["backups"], queryFn: () => api<BackupStatus>("/backups"), refetchInterval: 60_000 });
  if (status.isPending) return <Loading rows={3} />;
  if (status.isError) return <ErrorState error={status.error} retry={status.refetch} />;
  const { state, warn_hours, last_good, reports } = status.data;
  return (
    <div className="max-w-3xl space-y-5">
      <Section title="How backups are made" action={state === "ok" ? <Chip dot tone="green">Up to date</Chip> : state === "never" ? <Chip dot tone="amber">None yet</Chip> : <Chip dot tone="red">Needs attention</Chip>}>
        <div className="space-y-3 p-5">
          {state === "ok" && last_good && <p className="font-medium text-green-800">The last backup worked: {formatDateTime(last_good.created_at)}.</p>}
          {state === "never" && <p className="font-medium text-amber-800">No backup has been made yet.</p>}
          <p>A backup is made on the computer that runs the app, not from this page:</p>
          <pre className="overflow-x-auto rounded-lg border bg-muted px-3 py-2 font-mono text-xs">scripts/backup.sh</pre>
          <p className="text-muted-foreground">
            On a server, let it run every night (docs/server-setup.md, step 6). Admins are warned when a backup fails
            {warn_hours > 0 && `, and when none comes for ${warn_hours} hours`}. Keep a copy in another place as well: the app cannot check that.
          </p>
        </div>
      </Section>
      <Section title="Last backups">
        {reports.length === 0 ? <Empty inside>Nothing yet.</Empty> : (
          <ul className="divide-y">
            {reports.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-5 py-3.5">
                <Chip dot tone={r.ok ? "green" : "red"}>{r.ok ? "Worked" : "Failed"}</Chip>
                <span className="min-w-0 flex-1 basis-60 break-words text-muted-foreground">{details(r)}</span>
                <span className="text-xs text-muted-foreground">{formatDateTime(r.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}
