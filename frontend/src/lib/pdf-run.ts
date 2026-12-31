export type WaitingPdf = { bid_id: number; bid_number: string; url: string };
export type Arrived = { taken: number; bids: number[]; problem: string | null };
/** What the place for downloads shows: nothing of GeM's, a page of GeM, or it is gone. */
export type Shown = "ours" | "other" | "closed";
export type RunState = {
  state: "idle" | "running" | "stopped" | "finished";
  of: number;
  came: number;
  now: string | null; // the bid whose PDF was asked for last
  minutes: number | null; // about how long it still takes
  message: string;
};
export type Waiting = { waiting: WaitingPdf[]; fetching: boolean };
type Means = {
  look: () => Shown;
  open: (url: string) => void;
  arrived: (ids: number[]) => Promise<Arrived>;
  waiting: () => Promise<Waiting>;
  time: () => number;
  page: string; // what to say when GeM shows a page instead of a PDF
};

export const IDLE: RunState = { state: "idle", of: 0, came: 0, now: null, minutes: null, message: "" };
const LOOK_EVERY = 2000;
const LIST_EVERY = 15_000; // while "Fetch bids" brings more
const NEXT_AFTER = 20_000; // GeM may be slow. Going on sooner would cut off a download that has not begun
const LOST_AFTER = 120_000;
const NOTHING_AFTER = 90_000;
const AT_A_TIME = 5; // on their way, or being read
const IN_A_ROW = 3; // that did not come

type Todo = WaitingPdf & { tries: number };

/** Lets the browser download one PDF after the other. It goes on when the last one is in the app, never faster,
 * and stops by itself when GeM shows a page or nothing comes in. While "Fetch bids" runs, it takes up the new bids
 * as they come. Call tick about once a second. */
export class PdfRun {
  state: RunState;
  private todo: Todo[] = [];
  private asked = new Map<number, { pdf: Todo; at: number }>();
  private taken: number | null = null; // the app's count when the last one was asked for
  private free = false; // the last download is in the app, so the next one may begin
  private lastAsk = 0;
  private firstAsk = 0;
  private lastLook = -Infinity;
  private lastList = -Infinity;
  private more = true; // the list may grow
  private began: number;
  private lost = 0;
  private missed = new Set<number>();
  private busy = false;
  private ready = false;

  constructor(private means: Means, private changed: (state: RunState) => void) {
    this.began = means.time();
    this.state = { ...IDLE, state: "running" };
  }

  private set(changes: Partial<RunState>) {
    this.state = { ...this.state, ...changes };
    this.changed(this.state);
  }

  stop(message = "You stopped it.") {
    if (this.state.state === "running") this.set({ state: "stopped", message, minutes: null });
  }

  async tick() {
    if (this.state.state !== "running" || this.busy) return;
    const now = this.means.time();
    const shown = this.means.look();
    if (shown === "closed") return this.stop("The small window was closed.");
    if (shown === "other") {
      if (this.ready) return this.stop(this.means.page);
      if (now - this.began > NOTHING_AFTER) this.stop("The small window did not open properly.");
      return;
    }
    this.ready = true;
    if (now - this.lastLook >= LOOK_EVERY) {
      this.lastLook = now;
      this.busy = true;
      try {
        if (this.more && now - this.lastList >= LIST_EVERY) {
          this.list(await this.means.waiting());
          this.lastList = now;
        }
        this.take(await this.means.arrived([...this.asked.keys()]), now);
      } catch {
        // The app did not answer. The next look asks again, and nothing new is downloaded until then.
        return;
      } finally {
        this.busy = false;
      }
      if (this.state.state !== "running") return;
    }
    if (this.todo.length === 0 && this.asked.size === 0) {
      if (this.more) return; // the next bids are still to come
      const left = this.missed.size ? `${this.missed.size} did not come in. Press the button again to try them once more.` : "";
      return this.set({ state: "finished", message: left, now: null, minutes: null });
    }
    if (this.todo.length > 0 && this.taken !== null && this.asked.size < AT_A_TIME && (this.free || this.asked.size === 0 || now - this.lastAsk >= NEXT_AFTER)) {
      const pdf = this.todo.shift()!;
      this.asked.set(pdf.bid_id, { pdf: { ...pdf, tries: pdf.tries + 1 }, at: now });
      this.free = false;
      this.lastAsk = now;
      this.firstAsk ||= now;
      this.means.open(pdf.url);
      this.set({ now: pdf.bid_number });
    }
  }

  /** The app's own list, the best bids first. What is on its way, or did not come twice, is not asked for again. */
  private list({ waiting, fetching }: Waiting) {
    const tries = new Map(this.todo.map((p) => [p.bid_id, p.tries]));
    this.todo = waiting
      .filter((p) => !this.asked.has(p.bid_id) && !this.missed.has(p.bid_id))
      .map((p) => ({ ...p, tries: tries.get(p.bid_id) ?? 0 }))
      .sort((a, b) => a.tries - b.tries); // one that did not come is tried again at the end
    this.more = fetching;
    this.set({ of: this.state.came + this.todo.length + this.asked.size + this.missed.size });
  }

  private take(seen: Arrived, now: number) {
    if (this.taken !== null && seen.taken !== this.taken) this.free = true;
    this.taken = seen.taken;
    let came = this.state.came;
    for (const id of seen.bids) {
      if (!this.asked.delete(id)) continue;
      came += 1;
      this.lost = 0;
    }
    for (const [id, { pdf, at }] of this.asked) {
      if (now - at < LOST_AFTER) continue;
      this.asked.delete(id);
      this.lost += 1;
      if (pdf.tries < 2) this.todo.push(pdf);
      else this.missed.add(id);
    }
    const left = this.todo.length + this.asked.size;
    this.set({ came, minutes: came >= 3 ? Math.max(1, Math.round(((now - this.firstAsk) / came) * left / 60_000)) : null });
    if (seen.problem) return this.stop(seen.problem);
    const nothing = came === 0 && this.firstAsk > 0 && now - this.firstAsk > NOTHING_AFTER;
    if (nothing || this.lost >= IN_A_ROW) {
      this.stop(`${came ? "No more PDFs come in." : "No PDF came in."} If Chrome asked to download several files, press Allow. This works on the computer where the app runs, and the app must be running there.`);
    }
  }
}
