"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PdfProgress, stopPdfs, useBringPdfs } from "@/components/bid-pdfs";
import { ErrorState, Loading } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ComputerOff } from "@/components/waiting";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { api } from "@/lib/api";
import { formatDateTime, formatDollars, formatNumber } from "@/lib/format";
import type { Fetch, FetchStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const KEY = ["gem-fetch"];
const count = (n: number, one: string, many = `${one}s`) => `${formatNumber(n)} ${n === 1 ? one : many}`;

const useFetch = (open = false) =>
  useQuery({
    queryKey: KEY,
    queryFn: () => api<FetchStatus>("/gem/fetch"),
    refetchInterval: (q) => (q.state.data?.fetch?.state === "running" ? (open ? 2000 : 10_000) : false),
  });
/** Whether bids are coming in right now. */
export const useFetching = () => useFetch().data?.fetch?.state === "running";

/** The one button for new bids. The server gets them, for every active keyword, and this browser their PDFs. */
export function FetchBids() {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const pdfs = useBringPdfs();
  const status = useFetch(open);
  const running = status.data?.fetch?.state === "running";
  useEffect(() => {
    if (!running) return;
    const refresh = () => client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== KEY[0] }); // new bids can change every list
    const timer = setInterval(refresh, 15_000);
    return () => {
      clearInterval(timer);
      refresh();
      setTimeout(refresh, 5000); // the last scores come a little later
    };
  }, [running, client]);
  const onSuccess = (data: FetchStatus) => client.setQueryData(KEY, data);
  const start = useMutation({
    mutationFn: () => api<FetchStatus>("/gem/fetch", { method: "POST" }),
    onSuccess,
    // Also when no new bid can be fetched right now: other bids may still be without their PDF.
    onSettled: () => { if (pdfs.can()) pdfs.start(); },
  });
  const stop = useMutation({ mutationFn: () => api<FetchStatus>("/gem/fetch/stop", { method: "POST" }), onSuccess });
  const change = (yes: boolean) => {
    setOpen(yes);
    if (yes) {
      start.reset();
      client.invalidateQueries({ queryKey: KEY });
    }
  };

  return (
    <>
      <Button onClick={() => change(true)}>
        {running ? <Loader2 aria-hidden className="animate-spin" /> : <Download aria-hidden />}{running ? "Fetching bids…" : "Fetch bids"}
      </Button>
      <Dialog open={open} onOpenChange={change}>
        <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-lg">
          <DialogHeader><DialogTitle>Fetch bids from GeM</DialogTitle></DialogHeader>
          <ComputerOff />
          {status.isPending ? <Loading rows={3} />
            : status.isError ? <ErrorState error={status.error} retry={status.refetch} />
            : running ? <Running fetch={status.data.fetch!} stopping={stop.isPending || stop.isSuccess} onStop={() => { stopPdfs(); stop.mutate(); }} onClose={() => change(false)} />
            : <Ready status={status.data} withPdfs={open && pdfs.can()} starting={start.isPending} error={start.error} onStart={() => { stop.reset(); start.mutate(); }} onClose={() => change(false)} />}
        </DialogContent>
      </Dialog>
    </>
  );
}

function Ready({ status, withPdfs, starting, error, onStart, onClose }: { status: FetchStatus; withPdfs: boolean; starting: boolean; error: Error | null; onStart: () => void; onClose: () => void }) {
  return (
    <>
      {error ? <ErrorState error={error} /> : status.problem ? <ErrorState error={new Error(status.problem)} /> : status.fetch && <Outcome fetch={status.fetch} onClose={onClose} />}
      <DialogDescription>
        Reads <strong className="font-semibold text-foreground">every page</strong> of the GeM search for each of your <Link href="/keywords" onClick={onClose} className="font-medium text-primary hover:underline">active keywords</Link> ({formatNumber(status.keywords)}), reads the bid document of every new bid and scores it against your company profile.
      </DialogDescription>
      {withPdfs && <p className="text-muted-foreground">At the same time your browser downloads the <strong className="font-semibold text-foreground">PDF of every bid</strong>, and the app reads it. Keep this tab open. If Chrome asks to download several files, press Allow.</p>}
      <PdfProgress />
      <p className="text-muted-foreground">New bids appear under Find bids as they come in. You can close this window, or stop at any time and start again later.</p>
      <p className="text-xs text-muted-foreground">Uses your Apify credit: about half a cent for each new bid, and {formatDollars(status.left_today)} more at most today.</p>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button disabled={starting || !status.ready} onClick={onStart}><Download aria-hidden />Start fetching</Button>
      </DialogFooter>
    </>
  );
}

const cameIn = ({ counts: c }: Fetch) =>
  [count(c.created, "new bid"), `${formatNumber(c.updated + c.unchanged)} already here`, c.left_out && `${formatNumber(c.left_out)} left out`, c.failed && `${formatNumber(c.failed)} not saved`].filter(Boolean).join(", ");

/** How the last one ended. */
function Outcome({ fetch, onClose }: { fetch: Fetch; onClose: () => void }) {
  const finished = fetch.state === "finished";
  const good = finished && fetch.notes.length === 0; // with a note, something is still missing
  return (
    <div role="status" className={cn("space-y-1 rounded-xl border p-3 wrap-anywhere", good ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-amber-200 bg-amber-50 text-amber-900")}>
      <p className="font-medium">{finished ? (good ? "Finished" : "Finished, but not complete") : `Stopped${fetch.keyword ? ` at “${fetch.keyword}”` : ""}`}, {formatDateTime(fetch.at)}</p>
      {fetch.message && <p>{fetch.message}</p>}
      <p>{cameIn(fetch)}. <Link href="/inbox" onClick={onClose} className="font-medium underline underline-offset-2">See the new bids</Link></p>
      <Notes fetch={fetch} />
    </div>
  );
}

function Notes({ fetch: { notes } }: { fetch: Fetch }) {
  if (notes.length === 0) return null;
  return <ul aria-label="Not complete" className="max-h-40 list-disc overflow-y-auto pl-5">{notes.map((line, i) => <li key={i}>{line}</li>)}</ul>;
}

function Running({ fetch, stopping, onStop, onClose }: { fetch: Fetch; stopping: boolean; onStop: () => void; onClose: () => void }) {
  return (
    <>
      <div className="space-y-2 rounded-xl border bg-indigo-50/40 p-4 wrap-anywhere">
        <p role="status" className="flex items-center gap-2 font-medium"><Loader2 aria-hidden className="size-4 shrink-0 animate-spin text-indigo-700" />
          {stopping ? "Stopping…" : fetch.keyword ? `“${fetch.keyword}”, keyword ${formatNumber(fetch.position)} of ${formatNumber(fetch.of)}` : "Finishing…"}
        </p>
        <p>{cameIn(fetch)}</p>
        {fetch.message && <p className="text-amber-900">{fetch.message}</p>}
        <Notes fetch={fetch} />
      </div>
      <PdfProgress />
      <DialogDescription>Many bids take a while. You can close this window and go on working. New bids appear under Find bids as they come in.</DialogDescription>
      <DialogFooter>
        <Button variant="outline" disabled={stopping} onClick={onStop}>Stop</Button>
        <Button onClick={onClose}>Close window</Button>
      </DialogFooter>
    </>
  );
}
