import { describe, expect, it } from "vitest";
import type { SourceFile } from "./api";
import {
  conventionalEntryPoints,
  declaredDependencies,
  exampleQuestions,
  detectStack,
  estimateRemaining,
  formatDuration,
  isTestPath,
  manifestPaths,
  moduleOf,
  summarizeModules,
} from "./analysis";

const file = (path: string, language = "python", line_count = 10): SourceFile => ({
  path,
  language,
  line_count,
  size_bytes: line_count * 30,
});

describe("modules", () => {
  it("groups by top-level directory, one level deeper inside containers", () => {
    expect(moduleOf("README.md")).toBe("(root)");
    expect(moduleOf("backend/app/main.py")).toBe("backend");
    expect(moduleOf("src/click/core.py")).toBe("src/click");
    expect(moduleOf("packages/ui/index.ts")).toBe("packages/ui");
    expect(moduleOf("src/main.ts")).toBe("src");
  });

  it("summarises size, language and kind from real files", () => {
    const modules = summarizeModules([
      file("src/app/a.py", "python", 100),
      file("src/app/b.ts", "typescript", 20),
      file("tests/test_a.py", "python", 50),
      file("docs/intro.md", "markdown", 30),
    ]);
    expect(modules.map((m) => [m.name, m.kind, m.mainLanguage, m.lines])).toEqual([
      ["src/app", "source", "python", 120],
      ["tests", "tests", "python", 50],
      ["docs", "docs", "markdown", 30],
    ]);
  });

  it("recognises test files", () => {
    for (const p of ["tests/x.py", "a/test_b.py", "web/button.test.tsx", "pkg/x_test.go", "__tests__/a.js"])
      expect(isTestPath(p)).toBe(true);
    for (const p of ["src/testing.py", "src/contest.ts", "lib/attest.py"]) expect(isTestPath(p)).toBe(false);
  });
});

describe("entry points", () => {
  it("lists conventional entry-point files, shallow first, never tests", () => {
    const entries = conventionalEntryPoints([
      file("examples/demo/main.py"),
      file("manage.py"),
      file("src/app/page.tsx", "typescript"),
      file("tests/main.py"),
    ]);
    expect(entries.map((e) => e.path)).toEqual(["manage.py", "src/app/page.tsx", "examples/demo/main.py"]);
  });
});

describe("stack detection", () => {
  it("finds manifests at the root and one level down only", () => {
    const paths = manifestPaths([
      file("package.json", "json"),
      file("web/package.json", "json"),
      file("a/b/c/package.json", "json"),
      file("pyproject.toml", "toml"),
    ]);
    expect(paths).toEqual(["package.json", "pyproject.toml", "web/package.json"]);
  });

  it("reads dependencies from each manifest format", () => {
    expect(
      declaredDependencies("package.json", '{"dependencies":{"next":"15"},"devDependencies":{"vitest":"3"}}'),
    ).toEqual(["next", "vitest"]);
    expect(declaredDependencies("requirements.txt", "# c\nDjango>=5\n-r dev.txt\npytest==8\n")).toEqual([
      "Django",
      "pytest",
    ]);
    expect(
      declaredDependencies("pyproject.toml", '[project]\ndependencies = ["fastapi>=0.1", "sqlalchemy"]\n'),
    ).toEqual(["fastapi", "sqlalchemy"]);
    expect(declaredDependencies("go.mod", "module x\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0\n)\n")).toEqual([
      "github.com/gin-gonic/gin",
    ]);
    expect(declaredDependencies("package.json", "{not json")).toEqual([]);
  });

  it("names each detected technology with the manifest it came from", () => {
    const stack = detectStack([
      {
        path: "web/package.json",
        content: '{"dependencies":{"react":"19","vite":"6","left-pad":"1"}}',
      },
      { path: "requirements.txt", content: "flask\n" },
    ]);
    expect(stack).toEqual([
      { name: "React", category: "framework", evidence: "web/package.json" },
      { name: "Flask", category: "framework", evidence: "requirements.txt" },
      { name: "Vite", category: "tooling", evidence: "web/package.json" },
    ]);
  });
});

describe("indexing estimate", () => {
  it("needs observed progress before estimating", () => {
    expect(estimateRemaining([{ at: 0, done: 0 }], 100)).toBeNull();
    expect(
      estimateRemaining(
        [
          { at: 0, done: 10 },
          { at: 10_000, done: 10 },
        ],
        100,
      ),
    ).toBeNull();
  });

  it("projects the remaining time from the measured rate", () => {
    const eta = estimateRemaining(
      [
        { at: 0, done: 0 },
        { at: 10_000, done: 20 },
      ],
      100,
    );
    expect(eta?.perSecond).toBe(2);
    expect(eta?.seconds).toBe(40);
    expect(formatDuration(40)).toBe("40s");
    expect(formatDuration(125)).toBe("2m 05s");
  });
});

describe("exampleQuestions", () => {
  const file = (path: string, line_count = 10) => ({ path, language: "python", size_bytes: 1, line_count });

  it("grounds questions in the real entry point, top module and test coverage", () => {
    const questions = exampleQuestions([file("src/api/routes.py", 300), file("src/api/models.py", 200), file("main.py", 20)]);
    const texts = questions.map((q) => q.text);
    expect(texts).toContain("What happens when main.py runs?");
    expect(texts).toContain("Where would a new feature in src/api go, and what would it touch?");
    expect(texts).toContain("There are no test files. Which code would be most valuable to test first?");
    expect(new Set(questions.map((q) => q.group))).toEqual(new Set(["Understand", "Assess", "Change"]));
  });

  it("asks about coverage gaps when tests exist, and stays general without source files", () => {
    expect(exampleQuestions([file("src/a.py"), file("tests/test_a.py")]).map((q) => q.text)).toContain(
      "Which important behaviour is not covered by tests?",
    );
    expect(exampleQuestions([]).map((q) => q.text)).not.toContain(expect.stringContaining("undefined"));
  });
});
