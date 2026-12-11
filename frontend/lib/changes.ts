import type { ChangedSymbol, ChangeReport, ChangeReview, ChangeTarget, RiskLevel } from "./api";

export const RISK_LABEL: Record<RiskLevel, string> = { high: "High risk", medium: "Medium risk", low: "Low risk" };

const REF = /^[A-Za-z0-9][\w./-]{0,199}$/;
const isRef = (ref: string) => REF.test(ref) && !ref.includes("..");

/**
 * What the user typed, as something to analyse: `42`, `#42`, a pull request or compare link of
 * this repository, or `base...head` (two dots work too).
 */
export function parseChangeInput(input: string, repoFullName: string): ChangeTarget | { error: string } {
  const text = input.trim();
  if (!text) return { error: "Enter a pull request number or link, or two commits to compare (base...head)." };
  const number = text.match(/^#?(\d{1,8})$/);
  if (number) return { pull_request: Number(number[1]) };

  const link = text.match(/^https?:\/\/(?:www\.)?github\.com\/([^/\s]+)\/([^/\s]+)\/(pull|compare)\/([^\s?#]+)/i);
  if (link) {
    const [, owner, name, kind, rest] = link;
    if (`${owner}/${name}`.toLowerCase() !== repoFullName.toLowerCase()) {
      return { error: `That link is to ${owner}/${name}; this repository is ${repoFullName}.` };
    }
    if (kind.toLowerCase() === "pull") {
      const n = rest.match(/^(\d{1,8})/);
      return n ? { pull_request: Number(n[1]) } : { error: "That pull request link has no number." };
    }
    return parseRange(decodeURIComponent(rest));
  }
  if (text.includes("..")) return parseRange(text);
  return { error: "Enter a pull request number (42), its link, or two commits to compare (main...feature)." };
}

function parseRange(text: string): ChangeTarget | { error: string } {
  const separator = text.includes("...") ? "..." : "..";
  const [base, head, ...extra] = text.split(separator).map((s) => s.trim());
  if (extra.length || !base || !head || !isRef(base) || !isRef(head)) {
    return { error: "Compare two commits, branches or tags as base...head, e.g. main...feature/login." };
  }
  return { base, head };
}

/** `a message with `code` in it` → text and code segments, for rendering. */
export function codeSpans(text: string): { code: boolean; text: string }[] {
  return text
    .split("`")
    .map((part, i) => ({ code: i % 2 === 1, text: part }))
    .filter((s) => s.text);
}

/** Paths the change touches, before and after renames. */
export function changedPaths(report: ChangeReport): Set<string> {
  const paths = new Set<string>();
  for (const f of report.files) {
    paths.add(f.path);
    if (f.previous_path) paths.add(f.previous_path);
  }
  return paths;
}

/**
 * Where a cited line is on GitHub: lines in changed files at the change's head (its base for
 * removed definitions); other lines at the indexed commit the analysis read them from.
 */
export function blobUrl(
  report: ChangeReport,
  sourceUrl: string,
  path: string,
  line: number | null,
  base = false,
): string {
  const sha = changedPaths(report).has(path)
    ? base
      ? report.base_sha
      : report.head_sha
    : (report.indexed_sha ?? report.head_sha);
  return `${sourceUrl.replace(/\/$/, "")}/blob/${sha}/${path}${line ? `#L${line}` : ""}`;
}

export interface FileSymbols {
  path: string;
  symbols: ChangedSymbol[];
}

/** Changed definitions grouped by file, in report order; test code last. */
export function symbolsByFile(symbols: ChangedSymbol[]): FileSymbols[] {
  const groups = new Map<string, ChangedSymbol[]>();
  for (const s of symbols) {
    const path = s.node.path ?? "";
    groups.set(path, [...(groups.get(path) ?? []), s]);
  }
  return [...groups.entries()]
    .map(([path, items]) => ({ path, symbols: items }))
    .sort((a, b) => Number(a.symbols[0].node.test) - Number(b.symbols[0].node.test));
}

/** How old a change is and how far behind its base branch, in one line. */
export function freshnessText(f: ChangeReview["freshness"]): string | null {
  const parts: string[] = [];
  if (f.state) parts.push(f.state === "merged" ? "already merged" : f.state === "closed" ? "closed" : "open");
  if (f.age_days !== null) parts.push(f.age_days === 0 ? "opened today" : `opened ${f.age_days} days ago`);
  if (f.commits_behind !== null)
    parts.push(
      f.commits_behind === 0
        ? `up to date with ${f.base_ref ?? "its base"}`
        : `${f.commits_behind} commits behind ${f.base_ref ?? "its base"}`,
    );
  return parts.length ? parts.join(" · ") : null;
}
