"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Empty, ErrorState, Loading, PageHeader } from "@/components/common";
import { Timeline } from "@/components/timeline";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { LogEvent } from "@/lib/types";

const SIZE = 50;

export default function ActivityPage() {
  const log = useInfiniteQuery({
    queryKey: ["activity", "all"],
    queryFn: ({ pageParam }) => api<LogEvent[]>(`/activity?limit=${SIZE}${pageParam ? `&before=${pageParam}` : ""}`),
    initialPageParam: 0,
    getNextPageParam: (last) => (last.length === SIZE ? last[last.length - 1].id : undefined),
  });
  const events = log.data?.pages.flat() ?? [];
  return (
    <>
      <PageHeader title="Activity Log" description="Who did what, newest first." />
      {log.isPending ? <Loading /> : log.isError ? <ErrorState error={log.error} retry={log.refetch} /> : events.length === 0 ? <Empty>Nothing has happened yet.</Empty> : (
        <div className="panel p-5"><Timeline events={events} /></div>
      )}
      {log.hasNextPage && <Button className="mt-3" variant="outline" disabled={log.isFetchingNextPage} onClick={() => log.fetchNextPage()}>Show older</Button>}
    </>
  );
}
