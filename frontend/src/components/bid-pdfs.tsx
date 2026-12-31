"use client";

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { FileDown, Loader2 } from "lucide-react";
import Link from "next/link";
import { useSyncExternalStore } from "react";
import { useCan } from "@/components/me";
import { Button, buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { insidePage, smallWindow, type Place } from "@/lib/pdf-place";
import { IDLE, PdfRun, type Arrived, type RunState, type Waiting } from "@/lib/pdf-run";

type Pdfs = Waiting & { read: number; folder: boolean; taken: number };
const KEY = ["gem-pdfs"];
const load = () => api<Pdfs>("/gem/pdfs");
const NEEDS_WINDOW = "gem-pdfs-window"; // GeM never gave this browser a PDF without the small window
const NOT_HERE = "gem-pdfs-not-here"; // PDFs downloaded with this browser do not reach the app. It holds how many had come in until then

// Outside of React, so that it goes on while the person opens other pages of the app.
let state: RunState = IDLE;
let run: PdfRun | null = null;
let place: Place | null = null;
let clock: Worker | null = null;
let awake: WakeLockSentinel | null = null;
let refused = false; // GeM sent a page last time, so that the person has to see it
const listeners = new Set<() => void>();
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => void listeners.delete(f);
};
function show(next: RunState) {
  state = next;
  listeners.forEach((f) => f());
}
const usePdfRun = () => useSyncExternalStore(subscribe, () => state, () => IDLE);

/** A computer that goes to sleep would stop it. The browser lets go of this whenever the tab is out of sight. */
async function stayAwake() {
  if (document.visibilityState !== "visible" || !("wakeLock" in navigator) || (awake && !awake.released)) return;
  awake = await navigator.wakeLock.request("screen").catch(() => null); // refused, for example when the battery is low
  if (state.state !== "running") void awake?.release();
}

function begin(client: QueryClient) {
  if (state.state === "running") return;
  const window_ = refused || !!localStorage.getItem(NEEDS_WINDOW);
  place = window_ ? smallWindow() : insidePage();
  if (!place) {
    return show({ ...IDLE, state: "stopped", message: "The browser blocked the small window. Allow pop-ups for this site at the end of the address bar, then press the button again." });
  }
  const here = place;
  refused = false;
  let shown = 0, taken = 0;
  run = new PdfRun({
    ...here,
    arrived: async (ids) => {
      const seen = await api<Arrived>(`/gem/pdfs/arrived?${ids.map((id) => `bid=${id}`).join("&")}`);
      taken = seen.taken;
      return seen;
    },
    waiting: load,
    time: () => Date.now(),
  }, (next) => {
    show(next);
    const ended = next.state !== "running";
    if (next.came === 1) localStorage.removeItem(NOT_HERE);
    if (ended) {
      refused = here.look() === "other";
      if (refused && !window_ && next.came === 0) localStorage.setItem(NEEDS_WINDOW, "1");
      if (next.message.startsWith("No PDF came in")) localStorage.setItem(NOT_HERE, String(taken));
      clock?.terminate();
      void awake?.release();
      here.end();
    }
    if (ended || next.came >= shown + 10) {
      shown = next.came;
      client.invalidateQueries(); // the details can change every list
    }
  });
  show(run.state);
  clock = new Worker(new URL("../lib/clock.worker.ts", import.meta.url));
  clock.onmessage = () => {
    void stayAwake();
    void run?.tick();
  };
}

export const stopPdfs = () => run?.stop();

const WIDE = "(min-width: 48rem)"; // on a phone the PDFs would stay there

/** For "Fetch bids": the PDFs come along by themselves, where this browser can bring them to the app. */
export function useBringPdfs() {
  const client = useQueryClient();
  const pdfs = useQuery({ queryKey: KEY, queryFn: load, enabled: useCan()("work_bids") }).data;
  // When more PDFs came in since then, the app was only slow or not running, so it is tried again.
  const hopeless = () => localStorage.getItem(NOT_HERE) === String(pdfs?.taken);
  return {
    can: () => !!pdfs?.folder && window.matchMedia(WIDE).matches && !hopeless(),
    start: () => begin(client),
  };
}

const minutes = (n: number | null) => (n ? `, about ${formatNumber(n)} more ${n === 1 ? "minute" : "minutes"}` : "");

/** How far the PDFs are. Nothing while none is being downloaded. */
export function PdfProgress() {
  const now = usePdfRun();
  if (now.state !== "running") return null;
  return (
    <>
      <p role="status" aria-label="PDFs" className="font-medium">{now.of ? `${formatNumber(now.came)} of ${formatNumber(now.of)} PDFs read${minutes(now.minutes)}` : "Waiting for the first bid without a PDF…"}</p>
      <div aria-hidden className="h-1.5 max-w-md overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${now.of ? (100 * now.came) / now.of : 0}%` }} /></div>
      <p className="text-xs text-muted-foreground">Keep this tab open, and go on working. If Chrome asks to download several files, press Allow.</p>
    </>
  );
}

/** One line while PDFs come in, or while open bids are without theirs. Not on a phone: the PDFs would stay there. */
export function BidPdfs() {
  const can = useCan()("work_bids");
  const client = useQueryClient();
  const now = usePdfRun();
  const pdfs = useQuery({ queryKey: KEY, queryFn: load, enabled: can }).data;
  const running = now.state === "running";
  if (!can || !pdfs || (!running && pdfs.waiting.length === 0)) return null;
  const left = pdfs.waiting.length;
  return (
    <section aria-label="Bid PDFs" className="panel mb-6 hidden flex-wrap items-center gap-x-5 gap-y-3 p-4 md:flex">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-indigo-50 text-indigo-700">{running ? <Loader2 aria-hidden className="size-5 animate-spin" /> : <FileDown aria-hidden className="size-5" />}</span>
      <div className="min-w-0 flex-1 basis-80 space-y-1">
        {running ? <PdfProgress /> : (
          <>
            <p className="font-medium">{formatNumber(left)} open {left === 1 ? "bid is" : "bids are"} without {left === 1 ? "its" : "their"} PDF</p>
            {now.message && <p role="alert" className="text-amber-800">{now.message}</p>}
            <p className="text-xs text-muted-foreground">Only the PDF has each item’s specifications, the delivery places and the buyer’s own terms. Your browser downloads them from GeM one by one, the best bids first, and the app reads them. You can stop at any time.</p>
          </>
        )}
      </div>
      {running ? <Button variant="outline" onClick={stopPdfs}>Stop</Button>
        : pdfs.folder ? <Button onClick={() => begin(client)}><FileDown aria-hidden />{now.state === "stopped" ? "Go on" : "Read all PDFs"}</Button>
        : <Link href="/uploads" className={buttonVariants({ variant: "outline" })}>Turn on the Downloads folder first</Link>}
    </section>
  );
}
