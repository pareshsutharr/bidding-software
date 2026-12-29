import type { ImportResult } from "@/lib/types";

export function ImportSummary({ result: r }: { result: ImportResult }) {
  return (
    <div role="status" className={`mb-3 rounded-xl border p-4 ${r.failed ? "border-amber-200 bg-amber-50 text-amber-900" : "border-green-200 bg-green-50 text-green-900"}`}>
      <p className="font-medium">{r.created} added, {r.updated} changed, {r.unchanged} already the same, {r.failed} not read</p>
      {r.prices_ignored && <p>The purchase prices in this file were not saved. Only a manager can add them.</p>}
      {r.errors.length > 0 && <ul className="mt-1 list-disc pl-5">{r.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
      {r.failed > r.errors.length && <p>Only the first {r.errors.length} problems are shown.</p>}
    </div>
  );
}
