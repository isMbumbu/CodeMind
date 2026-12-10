/** Helpers for presenting the code graph: labels, grouping and module-level dependencies. */
import type { CodeNode, Finding, FindingKind, ImpactNode } from "./api";

/** A short, fixed-width badge for the kind of node. */
export function nodeBadge(node: CodeNode): string {
  if (node.type === "route") return "API";
  if (node.type === "file") return "file";
  if (node.type === "env") return "env";
  if (node.type === "external") return "pkg";
  switch (node.kind) {
    case "function":
      return "fn";
    case "method":
      return "method";
    case "class":
      return "class";
    case "model":
      return "model";
    case "interface":
      return "type";
    default:
      return node.kind ?? "def";
  }
}

/** "registration.py · L12" style location, or null when the node has no place in a file. */
export function nodeWhere(node: CodeNode): string | null {
  if (!node.path) return null;
  const file = node.path.split("/").pop();
  return node.line ? `${file}:${node.line}` : (file ?? null);
}

export interface DepthGroup {
  depth: number;
  label: string;
  items: ImpactNode[];
}

/** Dependents grouped by distance from the target: direct first. */
export function groupByDepth(nodes: ImpactNode[]): DepthGroup[] {
  const groups = new Map<number, ImpactNode[]>();
  for (const n of nodes) groups.set(n.depth, [...(groups.get(n.depth) ?? []), n]);
  return [...groups.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([depth, items]) => ({
      depth,
      label: depth === 1 ? "Direct" : `${depth} steps away`,
      items,
    }));
}

/** The package a file belongs to: its directory, at most three levels deep (backend/app/api). */
export function packageOf(path: string, depth = 3): string {
  const dirs = path.split("/").slice(0, -1);
  return dirs.length ? dirs.slice(0, depth).join("/") : "(root)";
}

export interface ModuleDependency {
  from: string;
  to: string;
  imports: number;
}

/** File imports rolled up to module-to-module dependencies, strongest first. */
export function moduleDependencies(
  imports: [string, string][],
  moduleOf: (path: string) => string,
): ModuleDependency[] {
  const counts = new Map<string, number>();
  for (const [a, b] of imports) {
    const from = moduleOf(a);
    const to = moduleOf(b);
    if (from === to) continue;
    const key = `${from}\u0000${to}`;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([key, n]) => {
      const [from, to] = key.split("\u0000");
      return { from, to, imports: n };
    })
    .sort((a, b) => b.imports - a.imports || a.from.localeCompare(b.from) || a.to.localeCompare(b.to));
}

export const FINDING_TITLES: Record<FindingKind, { title: string; help: string }> = {
  cycle: {
    title: "Circular imports",
    help: "Files that import each other. They cannot be changed or tested in isolation.",
  },
  untested: {
    title: "Called but untested",
    help: "Other code calls these, and no test reaches them (directly, through what tests call, or through an API test).",
  },
  unmatched_request: {
    title: "Requests to missing routes",
    help: "Frontend requests whose URL matches no route defined in the repository.",
  },
  unused: {
    title: "Possibly unused",
    help: "Nothing in the repository refers to these. Frameworks and dynamic access are invisible to static analysis, so check before deleting.",
  },
  parse_error: {
    title: "Files that could not be parsed",
    help: "These files are missing from the analysis.",
  },
};

const ORDER: FindingKind[] = ["cycle", "unmatched_request", "untested", "unused", "parse_error"];

export function groupFindings(findings: Finding[]): { kind: FindingKind; items: Finding[] }[] {
  return ORDER.map((kind) => ({
    kind,
    items: findings.filter((f) => f.kind === kind),
  })).filter((g) => g.items.length > 0);
}
