/** L-ranks from total prices: the cheapest is 1 and equal prices share a rank. A null price has no rank. */
export function ranksByPrice(prices: (string | null)[]): string[] {
  const known = prices.filter((p): p is string => !!p && !Number.isNaN(Number(p))).map(Number);
  return prices.map((p) => (p && !Number.isNaN(Number(p)) ? String(1 + known.filter((k) => k < Number(p)).length) : ""));
}
