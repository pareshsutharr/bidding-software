"use client";

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { FileDown, Loader2 } from "lucide-react";
import Link from "next/link";
import { useSyncExternalStore } from "react";
import { useCan } from "@/components/me";
import { Button, buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { IDLE, PdfRun, type Arrived, type RunState, type Shown, type WaitingPdf } from "@/lib/pdf-run";

type Pdfs = { read: number; waiting: WaitingPdf[]; folder: boolean };
const KEY = ["gem-pdfs"];

// Outside of React, so that it goes on while the person opens other pages of the app.
let state: RunState = IDLE;
let run: PdfRun | null = null;
let small: Window | null = null;
let clock: Worker | null = null;
let awake: WakeLockSentinel | null = null;
const listeners = new Set<() => void>();
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => void listeners.delete(f);
};
function show(next: RunState) {
  state = next;
  listeners.forEach((f) => f());
}

/** A computer that goes to sleep would stop it. The browser lets go of this whenever the tab is out of sight. */
async function stayAwake() {
  if (document.visibilityState !== "visible" || !("wakeLock" in navigator) || (awake && !awake.released)) return;
  awake = await navigator.wakeLock.request("screen").catch(() => null); // refused, for example when the battery is low
  if (state.state !== "running") void awake?.release();
}

function look(): Shown {
  if (!small || small.closed) return "closed";
  try {
    return small.location.pathname === "/pdf-window" && small.document.readyState === "complete" ? "ours" : "other";
  } catch {
    return "other"; // a page of another site, which this page may not look into
  }
}

/** Must be called by a click, or the browser does not open the window. */
function begin(pdfs: WaitingPdf[], client: QueryClient) {
  small?.close();
  small = window.open("/pdf-window", `gem-pdfs-${Date.now()}`, "popup,width=520,height=420");
  if (!small) {
    return show({ ...IDLE, state: "stopped", of: pdfs.length, message: "The browser blocked the small window. Allow pop-ups for this site at the end of the address bar, then press the button again." });
  }
  small.opener = null; // a page of GeM in it must not reach the app. So the app cannot close such a page either
  let shown = 0;
  run = new PdfRun(pdfs, {
    look,
    open: (url) => small?.location.assign(url),
    arrived: (ids) => api<Arrived>(`/gem/pdfs/arrived?${ids.map((id) => `bid=${id}`).join("&")}`),
    time: () => Date.now(),
  }, (next) => {
    show(next);
    const ended = next.state !== "running";
    if (ended) {
      clock?.terminate();
      void awake?.release();
      if (look() === "ours") small?.close(); // a page of GeM stays, so that the person can read it
    }
    if (ended || next.came >= shown + 10) {
      shown = next.came;
      client.invalidateQueries(); // the details can change every list
    }
  });
  show(run.state);
  clock?.terminate();
  clock = new Worker(new URL("../lib/clock.worker.ts", import.meta.url));
  clock.onmessage = () => {
    void stayAwake();
    void run?.tick();
  };
}

/** One line and one button while open bids are without their PDF. Not on a phone: the PDFs would stay there. */
export function BidPdfs() {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const now = useSyncExternalStore(subscribe, () => state, () => IDLE);
  const pdfs = useQuery({ queryKey: KEY, queryFn: () => api<Pdfs>("/gem/pdfs"), enabled: can }).data;
  const running = now.state === "running";
  if (!can || !pdfs || (!running && pdfs.waiting.length === 0)) return null;
  const left = pdfs.waiting.length;
  return (
    <section aria-label="Bid PDFs" className="panel mb-6 hidden flex-wrap items-center gap-x-5 gap-y-3 p-4 md:flex">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-indigo-50 text-indigo-700">{running ? <Loader2 aria-hidden className="size-5 animate-spin" /> : <FileDown aria-hidden className="size-5" />}</span>
      <div className="min-w-0 flex-1 basis-80 space-y-1">
        {running ? (
          <>
            <p role="status" className="font-medium">{formatNumber(now.came)} of {formatNumber(now.of)} PDFs read{now.minutes ? `, about ${formatNumber(now.minutes)} more ${now.minutes === 1 ? "minute" : "minutes"}` : ""}</p>
            <div aria-hidden className="h-1.5 max-w-md overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${(100 * now.came) / now.of}%` }} /></div>
            <p className="text-xs text-muted-foreground">Keep the small window and this tab open, and go on working. If Chrome asks to download several files, press Allow.</p>
          </>
        ) : (
          <>
            <p className="font-medium">{formatNumber(left)} open {left === 1 ? "bid is" : "bids are"} without {left === 1 ? "its" : "their"} PDF</p>
            {now.message && <p role="alert" className="text-amber-800">{now.message}</p>}
            <p className="text-xs text-muted-foreground">Only the PDF has each item’s specifications, the delivery places and the buyer’s own terms. Your browser downloads them from GeM one by one, the best bids first, and the app reads them. You can stop at any time.</p>
          </>
        )}
      </div>
      {running ? <Button variant="outline" onClick={() => run?.stop()}>Stop</Button>
        : pdfs.folder ? <Button onClick={() => begin(pdfs.waiting, client)}><FileDown aria-hidden />{now.state === "stopped" ? "Go on" : "Read all PDFs"}</Button>
        : <Link href="/uploads" className={buttonVariants({ variant: "outline" })}>Turn on the Downloads folder first</Link>}
    </section>
  );
}
