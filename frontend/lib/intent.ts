import type { CodeNode } from "./api";
import { parseChangeInput } from "./changes";

/**
 * Where an investigation starts. The developer describes what they need in one input and CodeMind
 * picks the capability: a pull request goes to Change Risk, a file, function or route to Change
 * Impact or Flow Trace, anything else to a question answered from the code. Nothing here guesses
 * at the code itself: names are resolved against the code graph (see `exactMatch`), and a name
 * that matches nothing exactly is never silently swapped for a similar one.
 */

/** A shortcut the developer chose, or "auto" to let the input decide. */
export type InvestigateMode = "auto" | "understand" | "impact" | "trace" | "change";
export type GraphMode = "impact" | "trace";

export type Intent =
  | { kind: "change"; input: string }
  | { kind: "target"; key: string; mode: GraphMode }
  | {
      kind: "lookup";
      query: string;
      mode: GraphMode;
      /** In "auto", a plain word that names nothing exactly is asked as a question instead. */
      fallbackToQuestion: boolean;
    }
  | { kind: "question"; text: string }
  | { kind: "invalid"; message: string };

const PULL_LINK = /^https?:\/\/(?:www\.)?github\.com\/[^/\s]+\/[^/\s]+\/(?:pull|compare)\//i;
const PULL_WORDS = /^(?:pr|pull request|pull)\s*#?\s*(\d{1,8})$/i;
const PULL_NUMBER = /^#\d{1,8}$/;
const RANGE = /^[^\s.][^\s]*?\.{2,3}[^\s.][^\s]*$/;
const ROUTE = /^(?:(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+)?\/[\w/{}:.<>*-]*$/i;
const IDENTIFIER = /^[A-Za-z_$][\w$]*(?:(?:\.|::|#)[A-Za-z_$][\w$]*)*(?:\(\))?$/;

/** Written like code rather than a word: snake_case, dotted, camelCase, a call or a route. */
function codeLike(text: string): boolean {
  return /[_.:#/()]/.test(text) || /[a-z][A-Z]/.test(text) || /^[A-Z][a-z]+[A-Z]/.test(text);
}

function graphMode(mode: InvestigateMode): GraphMode {
  return mode === "trace" ? "trace" : "impact";
}

/** `src/app.py`, `./src/app.py` or `src/app.py:42` → `src/app.py` if the repository has it. */
function knownPath(text: string, paths: ReadonlySet<string>): string | null {
  const path = text.replace(/^\.\//, "").replace(/:\d+(?:-\d+)?$/, "");
  return paths.has(path) ? path : null;
}

export function classifyInvestigation(
  input: string,
  mode: InvestigateMode,
  context: { repoFullName: string; paths: ReadonlySet<string> },
): Intent {
  const text = input.trim();
  if (!text) {
    return {
      kind: "invalid",
      message:
        mode === "change"
          ? "Paste a pull request link or number, or two commits to compare."
          : "Describe what you want to understand or change.",
    };
  }

  if (mode === "change") {
    const words = text.match(PULL_WORDS);
    const target = parseChangeInput(words ? `#${words[1]}` : text, context.repoFullName);
    return "error" in target ? { kind: "invalid", message: target.error } : { kind: "change", input: text };
  }
  if (mode === "understand") return { kind: "question", text };

  if (mode === "auto") {
    const words = text.match(PULL_WORDS);
    if (words) return { kind: "change", input: `#${words[1]}` };
    if (PULL_LINK.test(text) || PULL_NUMBER.test(text) || (RANGE.test(text) && !knownPath(text, context.paths))) {
      const target = parseChangeInput(text, context.repoFullName);
      if (!("error" in target)) return { kind: "change", input: text };
      if (PULL_LINK.test(text)) return { kind: "invalid", message: target.error };
    }
  }

  const path = knownPath(text, context.paths);
  if (path) return { kind: "target", key: `file:${path}`, mode: graphMode(mode) };

  const single = ROUTE.test(text) || IDENTIFIER.test(text);
  if (single || mode === "impact" || mode === "trace") {
    return {
      kind: "lookup",
      query: text.replace(/\(\)$/, ""),
      mode: graphMode(mode),
      fallbackToQuestion: mode === "auto" && !codeLike(text),
    };
  }
  return { kind: "question", text };
}

const lower = (s: string) => s.toLowerCase();

/**
 * The one node the query names exactly: same name (or the last part of a dotted name), same route,
 * or same file path. Ambiguous or partial matches return null, so the developer picks.
 */
export function exactMatch(nodes: CodeNode[], query: string): CodeNode | null {
  const q = lower(query.trim().replace(/\(\)$/, "")).replace(/::|#/g, ".");
  const hasMethod = /^(?:get|post|put|patch|delete|head|options)\s+/.test(q);
  const exact = nodes.filter((n) => {
    const name = lower(n.name);
    // Routes are named "GET /path": match the whole thing, or just the path when no method was typed.
    if (n.type === "route") return hasMethod ? name === q : name.split(" ", 2)[1] === q;
    if (n.type === "file") return lower(n.path ?? "") === q || name === q;
    // Definitions are named by qualified name (Class.method): the whole name, or its last parts.
    return name === q || name.endsWith(`.${q}`);
  });
  if (exact.length === 1) return exact[0];
  // Several definitions share the name: prefer the only one that is not a test.
  const nonTest = exact.filter((n) => !n.test);
  return nonTest.length === 1 ? nonTest[0] : null;
}
