import { expect, it } from "vitest";
import { PdfRun, type Shown } from "./pdf-run";

const pdfs = (n: number) => Array.from({ length: n }, (_, i) => ({ bid_id: i + 1, bid_number: `GEM/2026/B/${i + 1}`, url: `https://bidplus.gem.gov.in/showbidDocument/${i + 1}` }));

/** GeM, the browser and the app, with a clock that runs as fast as the test. A PDF is in the app `after` seconds later. */
function world(n: number, after: (bid: number, attempt: number) => number | null) {
  let now = 1_000_000;
  let shown: Shown = "ours";
  let answers = true;
  let problem: string | null = null;
  let list = { waiting: pdfs(n), fetching: false };
  const opened: { bid: number; at: number }[] = [];
  const run: PdfRun = new PdfRun({
    look: () => shown,
    page: "GeM showed a page.",
    waiting: async () => {
      if (!answers) throw new Error("no answer");
      return { ...list, waiting: list.waiting.filter((p) => !here().includes(p.bid_id)) };
    },
    time: () => now,
    open: (url) => opened.push({ bid: Number(url.split("/").pop()), at: now }),
    arrived: async (ids) => {
      if (!answers) throw new Error("no answer");
      return { taken: here().length, bids: ids.filter((id) => here().includes(id)), problem };
    },
  }, () => {});
  const here = () => opened.filter((o, i) => {
    const wait = after(o.bid, opened.slice(0, i).filter((x) => x.bid === o.bid).length + 1);
    return wait !== null && now - o.at >= wait * 1000;
  }).map((o) => o.bid);
  const seconds = async (count: number) => {
    for (let i = 0; i < count && run.state.state === "running"; i++) {
      now += 1000;
      await run.tick();
    }
  };
  return { run, opened, seconds, set: (changes: { shown?: Shown; answers?: boolean; problem?: string; list?: typeof list }) => {
    list = changes.list ?? list;
    shown = changes.shown ?? shown;
    answers = changes.answers ?? answers;
    problem = changes.problem ?? problem;
  } };
}

it("downloads one after the other, in the given order, until all are read", async () => {
  const w = world(12, () => 5);
  await w.seconds(300);
  expect(w.run.state).toMatchObject({ state: "finished", came: 12, of: 12, message: "" });
  expect(w.opened.map((o) => o.bid)).toEqual(pdfs(12).map((p) => p.bid_id));
  const gaps = w.opened.slice(1).map((o, i) => o.at - w.opened[i].at);
  expect(Math.min(...gaps)).toBeGreaterThanOrEqual(5000); // never before the last one is in the app
});

it("takes up new bids while they are being fetched, the best first, and ends after the last one", async () => {
  const w = world(0, () => 5);
  const all = pdfs(9);
  w.set({ list: { waiting: [], fetching: true } });
  await w.seconds(200); // the first keyword brings nothing for a long time
  expect(w.run.state).toMatchObject({ state: "running", of: 0 });
  w.set({ list: { waiting: all.slice(0, 5), fetching: true } });
  await w.seconds(22);
  const first = w.opened.map((o) => o.bid);
  w.set({ list: { waiting: [all[8], ...all.slice(0, 8)], fetching: true } }); // number 9 is the best of all
  await w.seconds(16);
  expect(w.opened.map((o) => o.bid)).toContain(9);
  expect(w.opened.findIndex((o) => o.bid === 9)).toBeLessThan(first.length + 4);
  await w.seconds(120);
  expect(w.run.state).toMatchObject({ state: "running", came: 9, of: 9 });
  w.set({ list: { waiting: all, fetching: false } });
  await w.seconds(30);
  expect(w.run.state).toMatchObject({ state: "finished", came: 9, of: 9 });
  expect(new Set(w.opened.map((o) => o.bid)).size).toBe(w.opened.length); // none twice
});

it("gives a slow download time, so that the next one does not cut it off", async () => {
  const w = world(2, () => 19);
  await w.seconds(17);
  expect(w.opened).toHaveLength(1);
  await w.seconds(60);
  expect(w.run.state).toMatchObject({ state: "finished", came: 2 });
});

it("stops when nothing comes in, and says what to do", async () => {
  const w = world(300, () => null);
  await w.seconds(600);
  expect(w.run.state.state).toBe("stopped");
  expect(w.run.state.message).toMatch(/^No PDF came in\..*press Allow/);
  expect(w.opened.length).toBeLessThanOrEqual(5);
});

it("stops when they stop coming, after eight more tries at most", async () => {
  const w = world(300, (bid) => (bid <= 10 ? 4 : null));
  await w.seconds(1200);
  expect(w.run.state).toMatchObject({ state: "stopped", came: 10 });
  expect(w.run.state.message).toMatch(/^No more PDFs come in\./);
  expect(w.opened.length).toBeLessThanOrEqual(18); // five on their way, and one for each of the three given up
});

it("tries a missing one once more, and says when it still did not come", async () => {
  const again = world(3, (bid, attempt) => (bid === 2 && attempt === 1 ? null : 4));
  await again.seconds(600);
  expect(again.run.state).toMatchObject({ state: "finished", came: 3, message: "" });
  expect(again.opened.map((o) => o.bid)).toEqual([1, 2, 3, 2]);
  const never = world(3, (bid) => (bid === 2 ? null : 4));
  await never.seconds(900);
  expect(never.run.state).toMatchObject({ state: "finished", came: 2 });
  expect(never.run.state.message).toMatch(/^1 did not come in/);
});

it("stops at once when GeM shows a page, for example a check for robots, or the window is closed", async () => {
  for (const [shown, message] of [["other", /^GeM showed a page\./], ["closed", /^The small window was closed/]] as const) {
    const w = world(50, () => 5);
    await w.seconds(20);
    const before = w.opened.length;
    w.set({ shown });
    await w.seconds(100);
    expect(w.run.state.state).toBe("stopped");
    expect(w.run.state.message).toMatch(message);
    expect(w.opened).toHaveLength(before);
  }
});

it("waits for the small window to open, but not for ever", async () => {
  const w = world(2, () => 5);
  w.set({ shown: "other" });
  await w.seconds(10);
  expect(w.opened).toHaveLength(0);
  w.set({ shown: "ours" });
  await w.seconds(60);
  expect(w.run.state.state).toBe("finished");
  const stuck = world(2, () => 5);
  stuck.set({ shown: "other" });
  await stuck.seconds(200);
  expect(stuck.run.state.state).toBe("stopped");
});

it("downloads nothing new while the app does not answer, and goes on after that", async () => {
  const w = world(8, () => 4);
  w.set({ answers: false });
  await w.seconds(40);
  expect(w.opened).toHaveLength(0);
  w.set({ answers: true });
  await w.seconds(200);
  expect(w.run.state).toMatchObject({ state: "finished", came: 8 });
});

it("passes on what is wrong with the folder, and stops when asked", async () => {
  const w = world(8, () => 4);
  w.set({ problem: "The app cannot open the Downloads folder." });
  await w.seconds(20);
  expect(w.run.state).toMatchObject({ state: "stopped", message: "The app cannot open the Downloads folder." });
  const asked = world(8, () => 4);
  await asked.seconds(10);
  asked.run.stop();
  const before = asked.opened.length;
  await asked.seconds(100);
  expect(asked.run.state.state).toBe("stopped");
  expect(asked.opened).toHaveLength(before);
});
