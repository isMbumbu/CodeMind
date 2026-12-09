import type { SourceFile } from "./api";

export interface TreeDir {
  kind: "dir";
  name: string;
  path: string;
  children: TreeNode[];
  fileCount: number;
}

export interface TreeFile {
  kind: "file";
  name: string;
  path: string;
  file: SourceFile;
}

export type TreeNode = TreeDir | TreeFile;

/** Build a directory tree from flat paths. Directories sort before files, each alphabetically. */
export function buildTree(files: SourceFile[]): TreeDir {
  const root: TreeDir = { kind: "dir", name: "", path: "", children: [], fileCount: 0 };
  for (const file of files) {
    const parts = file.path.split("/");
    let dir = root;
    dir.fileCount++;
    for (let i = 0; i < parts.length - 1; i++) {
      const path = parts.slice(0, i + 1).join("/");
      let next = dir.children.find((c): c is TreeDir => c.kind === "dir" && c.name === parts[i]);
      if (!next) {
        next = { kind: "dir", name: parts[i], path, children: [], fileCount: 0 };
        dir.children.push(next);
      }
      next.fileCount++;
      dir = next;
    }
    dir.children.push({ kind: "file", name: parts[parts.length - 1], path: file.path, file });
  }
  sortTree(root);
  return root;
}

function sortTree(dir: TreeDir) {
  dir.children.sort((a, b) =>
    a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "dir" ? -1 : 1,
  );
  for (const child of dir.children) if (child.kind === "dir") sortTree(child);
}

/** Every ancestor directory of a file path, e.g. "a/b/c.py" → ["a", "a/b"]. */
export function ancestors(path: string): string[] {
  const parts = path.split("/").slice(0, -1);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}

export interface LanguageShare {
  language: string;
  files: number;
  lines: number;
  share: number; // of all lines, 0–1
}

/** Language breakdown by line count, computed from the indexed files. */
export function languageBreakdown(files: SourceFile[]): LanguageShare[] {
  const totals = new Map<string, { files: number; lines: number }>();
  for (const f of files) {
    const t = totals.get(f.language) ?? { files: 0, lines: 0 };
    t.files++;
    t.lines += f.line_count;
    totals.set(f.language, t);
  }
  const allLines = files.reduce((sum, f) => sum + f.line_count, 0) || 1;
  return [...totals.entries()]
    .map(([language, t]) => ({ language, ...t, share: t.lines / allLines }))
    .sort((a, b) => b.lines - a.lines);
}

const NON_SOURCE = /(^|\/)(tests?|spec|__tests__|docs?|examples?|benchmarks?|scripts|\.[^/]+)\/|(^|\/)(test_[^/]*|[^/]*_test\.[^/]+|[^/]*\.(test|spec)\.[^/]+|setup\.py|conftest\.py)$/;

/**
 * Suggested questions grounded in what is actually indexed: the largest source files and the
 * main top-level directories. Falls back to generic questions when nothing is loaded yet.
 */
export function suggestQuestions(files: SourceFile[], limit = 4): string[] {
  const generic = ["Give me an overview of this project's architecture", "How are errors handled?"];
  // Prefer the project's own source: skip docs, config, tests, examples and tooling.
  const code = files.filter(
    (f) => !["markdown", "text", "json", "yaml", "toml", "rst", "ini"].includes(f.language) && !NON_SOURCE.test(f.path),
  );
  if (code.length === 0) return generic;
  const tree = buildTree(code);
  const dirs = tree.children.filter((c): c is TreeDir => c.kind === "dir").sort((a, b) => b.fileCount - a.fileCount);
  const largest = [...code].sort((a, b) => b.line_count - a.line_count);
  const questions = [generic[0]];
  if (largest[0]) questions.push(`What does ${largest[0].path} do?`);
  if (dirs[0]) questions.push(`How is the ${dirs[0].name}/ directory organized?`);
  if (largest[1]) questions.push(`How does ${largest[1].path} interact with the rest of the code?`);
  questions.push(generic[1]);
  return [...new Set(questions)].slice(0, limit);
}
