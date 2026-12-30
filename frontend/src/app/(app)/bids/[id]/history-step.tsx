"use client";

import { useQuery } from "@tanstack/react-query";
import { Chip, Empty, ErrorState, Loading, Section } from "@/components/common";
import { Timeline } from "@/components/timeline";
import { api } from "@/lib/api";
import { formatChange, formatDateTime } from "@/lib/format";
import type { AuditEvent, BidDetail } from "@/lib/types";

export function HistoryStep({ bid: b }: { bid: BidDetail }) {
  const events = useQuery({ queryKey: ["activity", String(b.id)], queryFn: () => api<AuditEvent[]>(`/bids/${b.id}/activity`) });
  return (
    <div className="space-y-5">
      <Section title="Changes to the bid" label="Versions" count={b.versions.length}>
        <ol className="divide-y">
          {b.versions.map((v) => (
            <li key={v.version_no} className="px-5 py-3.5">
              <p>
                <b>Version {v.version_no}</b>
                {v.is_material && <Chip tone="red" className="ml-2">Important change</Chip>}
                <span className="ml-2 text-xs text-muted-foreground">{formatDateTime(v.created_at)} · {v.created_by ?? "System"} · {v.source.replaceAll("_", " ")}</span>
              </p>
              {v.reason && <p className="text-muted-foreground">Reason: {v.reason}</p>}
              <ul className="mt-1">
                {Object.entries(v.changes).map(([field, change]) => (
                  <li key={field}>{field}: <del className="text-muted-foreground">{formatChange(field, change.old)}</del> → <ins className="font-medium no-underline">{formatChange(field, change.new)}</ins></li>
                ))}
                {v.version_no === 1 && <li className="text-muted-foreground">First recorded</li>}
              </ul>
            </li>
          ))}
        </ol>
      </Section>
      <Section title="Everything that happened" label="Activity" id="part-activity">
        <div className="p-5">
          {events.isPending ? <Loading rows={3} /> : events.isError ? <ErrorState error={events.error} retry={events.refetch} /> : events.data.length === 0 ? <Empty inside>Nothing has happened to this bid yet.</Empty> : <Timeline events={events.data} />}
        </div>
      </Section>
    </div>
  );
}
