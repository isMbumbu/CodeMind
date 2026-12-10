/**
 * Repository facts derived from indexed data only: file paths, sizes and the contents of
 * dependency manifests. Nothing here guesses at behaviour; every derived fact names its basis.
 */
import type { SourceFile } from "./api";

const TEST_PATH =
  /(^|\/)(tests?|__tests__|spec|specs|e2e)\/|(^|\/)(test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(test|spec)\.[^/]+|conftest\.py)$/;
const DOC_LANGUAGES = new Set(["markdown", "rst", "text"]);
const CONFIG_LANGUAGES = new Set(["json", "yaml", "toml", "ini"]);

export function isTestPath(path: string): boolean {
  return TEST_PATH.test(path);
}

export type ModuleKind = "source" | "tests" | "docs" | "config";

export interface ModuleSummary {
  name: string;
  files: number;
  lines: number;
  testFiles: number;
  mainLanguage: string;
  kind: ModuleKind;
}

// Directories that only contain the real modules: group one level deeper.
const CONTAINERS = new Set(["src", "lib", "source", "pkg", "packages", "apps", "services", "libs", "internal", "cmd"]);

/** The module a file belongs to: its top-level directory, or one level deeper inside a
 *  container directory such as `src/` or `packages/`. Root files belong to "(root)". */
export function moduleOf(path: string): string {
  const parts = path.split("/");
  if (parts.length === 1) return "(root)";
  if (CONTAINERS.has(parts[0]) && parts.length > 2) return `${parts[0]}/${parts[1]}`;
  return parts[0];
}

export function summarizeModules(files: SourceFile[]): ModuleSummary[] {
  const groups = new Map<string, SourceFile[]>();
  for (const f of files) {
    const key = moduleOf(f.path);
    groups.set(key, [...(groups.get(key) ?? []), f]);
  }
  const result: ModuleSummary[] = [];
  for (const [name, members] of groups) {
    const lines = members.reduce((sum, f) => sum + f.line_count, 0);
    const byLanguage = new Map<string, number>();
    for (const f of members) byLanguage.set(f.language, (byLanguage.get(f.language) ?? 0) + f.line_count);
    const mainLanguage = [...byLanguage.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? "unknown";
    const testFiles = members.filter((f) => isTestPath(f.path)).length;
    const kind: ModuleKind =
      testFiles === members.length
        ? "tests"
        : DOC_LANGUAGES.has(mainLanguage)
          ? "docs"
          : CONFIG_LANGUAGES.has(mainLanguage)
            ? "config"
            : "source";
    result.push({
      name,
      files: members.length,
      lines,
      testFiles,
      mainLanguage,
      kind,
    });
  }
  return result.sort((a, b) => b.lines - a.lines);
}

/** Files whose names follow a framework's or language's entry-point convention. */
const ENTRY_PATTERNS: [RegExp, string][] = [
  [/(^|\/)__main__\.py$/, "Python package entry (__main__.py)"],
  [/(^|\/)manage\.py$/, "Django management script"],
  [/(^|\/)(wsgi|asgi)\.py$/, "WSGI/ASGI application"],
  [/(^|\/)main\.py$/, "main.py"],
  [/(^|\/)app\.py$/, "app.py"],
  [/^(src\/)?app\/(page|layout)\.(t|j)sx?$/, "Next.js app router root"],
  [/^(src\/)?pages\/_app\.(t|j)sx?$/, "Next.js pages root"],
  [/^(src\/)?(main|index)\.(t|j)sx?$/, "Module root (index/main)"],
  [/(^|\/)server\.(t|j)s$/, "server.ts / server.js"],
  [/(^|\/)main\.go$/, "Go main package"],
  [/^src\/main\.rs$/, "Rust binary"],
];

export interface EntryPoint {
  path: string;
  reason: string;
}

export function conventionalEntryPoints(files: SourceFile[], limit = 8): EntryPoint[] {
  const found: EntryPoint[] = [];
  for (const f of files) {
    if (isTestPath(f.path)) continue;
    const match = ENTRY_PATTERNS.find(([re]) => re.test(f.path));
    if (match) found.push({ path: f.path, reason: match[1] });
  }
  // The repository's own entry points first: shallow paths, examples and demos last.
  const rank = (p: string) => p.split("/").length + (/(^|\/)(examples?|demos?|samples?)\//.test(p) ? 10 : 0);
  return found.sort((a, b) => rank(a.path) - rank(b.path)).slice(0, limit);
}

// ---------- Stack detection from dependency manifests ----------

export const MANIFEST_NAMES = [
  "package.json",
  "pyproject.toml",
  "requirements.txt",
  "go.mod",
  "Cargo.toml",
  "Gemfile",
  "composer.json",
] as const;

/** Manifests at the root or one directory down (monorepo packages), at most `limit`. */
export function manifestPaths(files: SourceFile[], limit = 6): string[] {
  return files
    .map((f) => f.path)
    .filter((p) => {
      const parts = p.split("/");
      return parts.length <= 3 && (MANIFEST_NAMES as readonly string[]).includes(parts[parts.length - 1]);
    })
    .sort((a, b) => a.split("/").length - b.split("/").length || a.localeCompare(b))
    .slice(0, limit);
}

export type StackCategory = "framework" | "data" | "testing" | "tooling";

export interface StackItem {
  name: string;
  category: StackCategory;
  evidence: string; // the manifest the dependency was declared in
}

// Package name (exact, lower-case) -> display name and category.
const KNOWN: Record<string, [string, StackCategory]> = {
  next: ["Next.js", "framework"],
  react: ["React", "framework"],
  vue: ["Vue", "framework"],
  nuxt: ["Nuxt", "framework"],
  svelte: ["Svelte", "framework"],
  "@sveltejs/kit": ["SvelteKit", "framework"],
  "@angular/core": ["Angular", "framework"],
  express: ["Express", "framework"],
  fastify: ["Fastify", "framework"],
  "@nestjs/core": ["NestJS", "framework"],
  "react-native": ["React Native", "framework"],
  electron: ["Electron", "framework"],
  vite: ["Vite", "tooling"],
  tailwindcss: ["Tailwind CSS", "tooling"],
  typescript: ["TypeScript", "tooling"],
  prisma: ["Prisma", "data"],
  "@prisma/client": ["Prisma", "data"],
  mongoose: ["Mongoose", "data"],
  "drizzle-orm": ["Drizzle", "data"],
  typeorm: ["TypeORM", "data"],
  "@supabase/supabase-js": ["Supabase", "data"],
  firebase: ["Firebase", "data"],
  jest: ["Jest", "testing"],
  vitest: ["Vitest", "testing"],
  "@playwright/test": ["Playwright", "testing"],
  cypress: ["Cypress", "testing"],
  django: ["Django", "framework"],
  flask: ["Flask", "framework"],
  fastapi: ["FastAPI", "framework"],
  starlette: ["Starlette", "framework"],
  click: ["Click", "framework"],
  typer: ["Typer", "framework"],
  sqlalchemy: ["SQLAlchemy", "data"],
  alembic: ["Alembic", "data"],
  pydantic: ["Pydantic", "data"],
  celery: ["Celery", "tooling"],
  pandas: ["pandas", "data"],
  numpy: ["NumPy", "data"],
  torch: ["PyTorch", "framework"],
  tensorflow: ["TensorFlow", "framework"],
  pytest: ["pytest", "testing"],
  "github.com/gin-gonic/gin": ["Gin", "framework"],
  "github.com/labstack/echo/v4": ["Echo", "framework"],
  "github.com/gofiber/fiber/v2": ["Fiber", "framework"],
  actix_web: ["Actix Web", "framework"],
  "actix-web": ["Actix Web", "framework"],
  axum: ["Axum", "framework"],
  tokio: ["Tokio", "tooling"],
  rails: ["Ruby on Rails", "framework"],
  sinatra: ["Sinatra", "framework"],
  "laravel/framework": ["Laravel", "framework"],
};

/** Dependency names declared in a manifest. Parsing is deliberately simple and tolerant:
 *  unparseable content yields no dependencies rather than guesses. */
export function declaredDependencies(path: string, content: string): string[] {
  const name = path.split("/").pop() ?? path;
  try {
    if (name === "package.json" || name === "composer.json") {
      const json = JSON.parse(content) as Record<string, unknown>;
      const keys = ["dependencies", "devDependencies", "peerDependencies", "require", "require-dev"];
      return keys.flatMap((k) => Object.keys((json[k] as Record<string, unknown> | undefined) ?? {}));
    }
  } catch {
    return [];
  }
  const names = new Set<string>();
  const pep508 = /^\s*["']?([A-Za-z0-9][A-Za-z0-9._-]*)/;
  if (name === "requirements.txt") {
    for (const line of content.split("\n")) {
      if (line.trim().startsWith("#") || line.trim().startsWith("-")) continue;
      const m = pep508.exec(line);
      if (m) names.add(m[1]);
    }
  } else if (name === "pyproject.toml") {
    // PEP 621 dependency arrays and Poetry dependency tables.
    for (const block of content.matchAll(/dependencies\s*=\s*\[([^\]]*)\]/g)) {
      for (const item of block[1].matchAll(/["']([A-Za-z0-9][A-Za-z0-9._-]*)/g)) names.add(item[1]);
    }
    for (const table of content.matchAll(/\[tool\.poetry\.(?:dev-)?dependencies\]([^[]*)/g)) {
      for (const line of table[1].split("\n")) {
        const m = /^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*=/.exec(line);
        if (m && m[1] !== "python") names.add(m[1]);
      }
    }
  } else if (name === "go.mod") {
    for (const m of content.matchAll(/^\s*(?:require\s+)?([a-z0-9.-]+\.[a-z]+\/[^\s]+)\s+v/gm)) names.add(m[1]);
  } else if (name === "Cargo.toml") {
    for (const table of content.matchAll(/\[(?:dev-)?dependencies\]([^[]*)/g)) {
      for (const line of table[1].split("\n")) {
        const m = /^\s*([A-Za-z0-9_-]+)\s*=/.exec(line);
        if (m) names.add(m[1]);
      }
    }
  } else if (name === "Gemfile") {
    for (const m of content.matchAll(/^\s*gem\s+["']([^"']+)["']/gm)) names.add(m[1]);
  }
  return [...names];
}

export function detectStack(manifests: { path: string; content: string }[]): StackItem[] {
  const seen = new Map<string, StackItem>();
  for (const { path, content } of manifests) {
    for (const dep of declaredDependencies(path, content)) {
      const known = KNOWN[dep.toLowerCase()];
      if (known && !seen.has(known[0]))
        seen.set(known[0], {
          name: known[0],
          category: known[1],
          evidence: path,
        });
    }
  }
  const order: StackCategory[] = ["framework", "data", "testing", "tooling"];
  return [...seen.values()].sort((a, b) => order.indexOf(a.category) - order.indexOf(b.category));
}

// ---------- Indexing rate ----------

export interface RateSample {
  at: number; // ms
  done: number;
}

/** Throughput (items/s) and seconds remaining, from progress samples observed while polling.
 *  Null until two samples at least 3 s apart show progress: no estimate is better than a wrong one. */
export function estimateRemaining(samples: RateSample[], total: number): { perSecond: number; seconds: number } | null {
  if (samples.length < 2) return null;
  const first = samples[0];
  const last = samples[samples.length - 1];
  const elapsed = (last.at - first.at) / 1000;
  const progressed = last.done - first.done;
  if (elapsed < 3 || progressed <= 0) return null;
  const perSecond = progressed / elapsed;
  return { perSecond, seconds: Math.max(0, (total - last.done) / perSecond) };
}

export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return m < 60 ? `${m}m ${s.toString().padStart(2, "0")}s` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

export type QuestionGroup = "Understand" | "Assess" | "Change";

export interface ExampleQuestion {
  group: QuestionGroup;
  text: string;
}

/**
 * Starting questions built from the repository's real structure: its largest source module, its
 * conventional entry point and whether it has tests. Nothing is assumed that the file list does
 * not show; with no source files only the general questions remain.
 */
export function exampleQuestions(files: SourceFile[]): ExampleQuestion[] {
  const modules = summarizeModules(files).filter((m) => m.kind === "source");
  const entry = conventionalEntryPoints(files, 1)[0];
  const tests = files.filter((f) => isTestPath(f.path)).length;
  const top = modules[0];
  const out: ExampleQuestion[] = [];
  out.push({ group: "Understand", text: "Give me an overview of the architecture and its main flow" });
  if (entry) out.push({ group: "Understand", text: `What happens when ${entry.path} runs?` });
  else if (top) out.push({ group: "Understand", text: `What are the responsibilities of ${top.name}?` });
  out.push({ group: "Assess", text: "Rate the code quality and name the three biggest risks" });
  out.push({
    group: "Assess",
    text: tests === 0 ? "There are no test files. Which code would be most valuable to test first?" : "Which important behaviour is not covered by tests?",
  });
  if (top) out.push({ group: "Change", text: `Where would a new feature in ${top.name} go, and what would it touch?` });
  out.push({ group: "Change", text: "Where is error handling missing or inconsistent?" });
  return out;
}
