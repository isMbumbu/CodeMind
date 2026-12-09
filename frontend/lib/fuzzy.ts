/**
 * Subsequence fuzzy match. Returns a score (higher is better) or null when `query` is not a
 * subsequence of `text`. Consecutive runs, word starts and matches in the last path segment score
 * higher, so "corepy" ranks src/click/core.py above src/click/_compat.py.
 */
export function fuzzyScore(query: string, text: string): number | null {
  const q = query.toLowerCase().replace(/\s+/g, "");
  if (!q) return 0;
  const t = text.toLowerCase();
  const lastSlash = t.lastIndexOf("/");
  let score = 0;
  let ti = 0;
  let run = 0;
  for (const ch of q) {
    const found = t.indexOf(ch, ti);
    if (found === -1) return null;
    run = found === ti ? run + 1 : 1;
    score += run * 2;
    const prev = t[found - 1];
    if (found === 0 || prev === "/" || prev === "_" || prev === "-" || prev === "." || prev === " ") score += 3;
    if (found > lastSlash) score += 1;
    ti = found + 1;
  }
  // A contiguous match beats a scattered one, most of all inside the file name.
  const at = t.lastIndexOf(q);
  if (at > lastSlash) score += 40;
  else if (at !== -1) score += 20;
  return score - t.length * 0.01;
}
