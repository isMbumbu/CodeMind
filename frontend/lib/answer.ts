/**
 * The answer format the backend asks the model for: Markdown with "## Findings",
 * "## Explanation", "## Risks", "## Recommendations" and "## Not shown in the excerpts" sections. Splitting
 * on those headings lets each section be presented for what it is. Anything else (an answer
 * without sections, or text before the first heading) is kept as a plain section, so no model
 * output is ever dropped.
 */

export type SectionKind = "findings" | "explanation" | "risks" | "recommendations" | "gaps" | "other";

export interface AnswerSection {
  kind: SectionKind;
  /** The heading as the model wrote it; null for text outside any heading. */
  title: string | null;
  body: string;
}

const KINDS: [RegExp, SectionKind][] = [
  [/^findings?$/i, "findings"],
  [/^(explanation|evidence)$/i, "explanation"],
  [/^(risks?|concerns?|potential risks?)$/i, "risks"],
  [/^recommendations?$/i, "recommendations"],
  [/^not (shown|covered|found|visible) in the excerpts$/i, "gaps"],
];

function kindOf(title: string): SectionKind {
  const clean = title.replace(/[*_`]/g, "").trim();
  return KINDS.find(([pattern]) => pattern.test(clean))?.[1] ?? "other";
}

export function splitSections(markdown: string): AnswerSection[] {
  const sections: AnswerSection[] = [];
  let current: AnswerSection = { kind: "other", title: null, body: "" };
  let inFence = false;
  for (const line of markdown.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) inFence = !inFence;
    const heading = !inFence ? /^##\s+(.+?)\s*#*\s*$/.exec(line) : null;
    if (heading) {
      if (current.body.trim() || current.title) sections.push({ ...current, body: current.body.trim() });
      current = { kind: kindOf(heading[1]), title: heading[1].trim(), body: "" };
    } else {
      current.body += `${line}\n`;
    }
  }
  if (current.body.trim() || current.title) sections.push({ ...current, body: current.body.trim() });
  return sections;
}

/** The citations ([path:lines]) written in a piece of the answer, for a per-section count. */
export function countReferences(markdown: string): number {
  let inFence = false;
  let count = 0;
  for (const line of markdown.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) inFence = !inFence;
    else if (!inFence) count += (line.match(/\[[^\]\s:]+:\d+(?:[-\u2013]\d+)?\]/g) ?? []).length;
  }
  return count;
}

/** True when the answer uses the structured format (at least one recognised section). */
export function isStructured(sections: AnswerSection[]): boolean {
  return sections.some((s) => s.kind !== "other");
}
