import { describe, expect, it } from "vitest";
import type { SourceFile } from "./api";
import { ancestors, buildTree, languageBreakdown, suggestQuestions } from "./tree";

const file = (path: string, language = "python", line_count = 10): SourceFile => ({
  path,
  language,
  line_count,
  size_bytes: line_count * 30,
});

describe("buildTree", () => {
  it("nests paths, counts files per directory and sorts directories first", () => {
    const tree = buildTree([file("README.md", "markdown"), file("src/b.py"), file("src/a/x.py"), file("setup.py")]);
    expect(tree.fileCount).toBe(4);
    expect(tree.children.map((c) => c.name)).toEqual(["src", "README.md", "setup.py"]);
    const src = tree.children[0];
    expect(src.kind === "dir" && src.fileCount).toBe(2);
    expect(src.kind === "dir" && src.children.map((c) => c.path)).toEqual(["src/a", "src/b.py"]);
  });

  it("lists the ancestors of a path", () => {
    expect(ancestors("a/b/c.py")).toEqual(["a", "a/b"]);
    expect(ancestors("c.py")).toEqual([]);
  });
});

describe("languageBreakdown", () => {
  it("weights languages by line count", () => {
    const shares = languageBreakdown([file("a.py", "python", 300), file("b.ts", "typescript", 100)]);
    expect(shares.map((s) => [s.language, s.share])).toEqual([
      ["python", 0.75],
      ["typescript", 0.25],
    ]);
  });
});

describe("suggestQuestions", () => {
  it("refers only to files and directories that exist", () => {
    const files = [
      file("src/click/core.py", "python", 3000),
      file("src/click/types.py", "python", 900),
      file("docs/x.md", "markdown", 5000),
      file("tests/test_core.py", "python", 4000),
    ];
    const questions = suggestQuestions(files);
    expect(questions).toContain("What does src/click/core.py do?");
    expect(questions).toContain("How is the src/ directory organized?");
    expect(questions.join(" ")).not.toMatch(/docs\/x\.md|tests\//);
  });

  it("falls back to generic questions without files", () => {
    expect(suggestQuestions([])).toHaveLength(2);
  });
});
