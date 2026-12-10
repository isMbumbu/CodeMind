import type { Citation } from "./api";

/** An inline reference written by the model, e.g. `[src/auth.py:12-20]`. */
export interface CitationRef {
  path: string;
  start: number;
  end: number;
}

// [path:12], [path:12-20], [path:L12-L20]. Any dash is accepted between the numbers: models
// write en dashes and non-breaking hyphens (U+2011, gpt-oss). The path may not contain
// whitespace, brackets or colons.
const REF_PATTERN = /\[([^\[\]\s:]+):L?(\d+)(?:\s*[-\u2010-\u2015\u2212]\s*L?(\d+))?\](?!\()/g;
const CITE_PREFIX = "#cite:";

export function parseRef(match: RegExpExecArray): CitationRef {
  const start = Number(match[2]);
  const end = match[3] ? Number(match[3]) : start;
  return { path: match[1], start: Math.min(start, end), end: Math.max(start, end) };
}

/** Index of the retrieved citation that supports a reference: same file, overlapping lines. */
export function findSupportingCitation(ref: CitationRef, citations: Citation[]): number {
  return citations.findIndex((c) => c.path === ref.path && ref.start <= c.end_line && ref.end >= c.start_line);
}

/**
 * Rewrite inline references as Markdown links with a `#cite:` href, so the renderer can turn them
 * into interactive chips. Fenced code blocks and inline code are left untouched.
 */
export function linkifyCitations(markdown: string): string {
  return markdown
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) => {
      if (i % 2 === 1) return part; // code: odd indexes are the captured delimiters
      return part.replace(REF_PATTERN, (...args) => {
        const ref = parseRef(args as unknown as RegExpExecArray);
        return `[${ref.path}:${ref.start}-${ref.end}](${CITE_PREFIX}${encodeURIComponent(ref.path)}:${ref.start}-${ref.end})`;
      });
    })
    .join("");
}

/** Inverse of the href produced by `linkifyCitations`; null for ordinary links. */
export function refFromHref(href: string | undefined): CitationRef | null {
  if (!href?.startsWith(CITE_PREFIX)) return null;
  const match = /^(.*):(\d+)-(\d+)$/.exec(href.slice(CITE_PREFIX.length));
  if (!match) return null;
  return { path: decodeURIComponent(match[1]), start: Number(match[2]), end: Number(match[3]) };
}

export function citationAnchorId(messageId: string, index: number): string {
  return `citation-${messageId}-${index}`;
}
