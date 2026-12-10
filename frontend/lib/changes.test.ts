import { describe, expect, it } from "vitest";
import type { ChangedSymbol, ChangeReport, CodeNode } from "./api";
import { blobUrl, codeSpans, parseChangeInput, symbolsByFile } from "./changes";

const REPO = "acme/shop";

const node = (over: Partial<CodeNode> = {}): CodeNode => ({
  key: "sym:a.py#f",
  type: "symbol",
  name: "f",
  kind: "function",
  path: "a.py",
  line: 1,
  end_line: 2,
  signature: null,
  test: false,
  ...over,
});

const symbol = (over: Partial<ChangedSymbol> = {}, n: Partial<CodeNode> = {}): ChangedSymbol => ({
  node: node(n),
  change: "modified",
  lines_changed: 1,
  signature_before: null,
  signature_after: null,
  signature_changed: false,
  dependents: 0,
  direct_dependents: [],
  routes: [],
  tests: [],
  covered: false,
  stale_callers: [],
  ...over,
});

describe("parseChangeInput", () => {
  it("reads pull request numbers and links", () => {
    expect(parseChangeInput("42", REPO)).toEqual({ pull_request: 42 });
    expect(parseChangeInput(" #7 ", REPO)).toEqual({ pull_request: 7 });
    expect(parseChangeInput("https://github.com/Acme/Shop/pull/12/files", REPO)).toEqual({ pull_request: 12 });
  });

  it("reads commit ranges and compare links", () => {
    expect(parseChangeInput("main...feature/login", REPO)).toEqual({ base: "main", head: "feature/login" });
    expect(parseChangeInput("v1.0..v1.1", REPO)).toEqual({ base: "v1.0", head: "v1.1" });
    expect(parseChangeInput("https://github.com/acme/shop/compare/main...dev", REPO)).toEqual({
      base: "main",
      head: "dev",
    });
  });

  it("refuses other repositories and malformed input", () => {
    expect(parseChangeInput("https://github.com/other/repo/pull/3", REPO)).toHaveProperty("error");
    expect(parseChangeInput("", REPO)).toHaveProperty("error");
    expect(parseChangeInput("fix the login bug", REPO)).toHaveProperty("error");
    expect(parseChangeInput("main...a...b", REPO)).toHaveProperty("error");
    expect(parseChangeInput("main...-rf", REPO)).toHaveProperty("error");
  });
});

describe("report helpers", () => {
  it("splits backticked code out of risk messages", () => {
    expect(codeSpans("`old` is removed, but `user` uses it.")).toEqual([
      { code: true, text: "old" },
      { code: false, text: " is removed, but " },
      { code: true, text: "user" },
      { code: false, text: " uses it." },
    ]);
  });

  it("links changed files to the change's commits and the rest to the indexed commit", () => {
    const report = {
      files: [{ path: "a.py", previous_path: null }],
      base_sha: "base",
      head_sha: "head",
      indexed_sha: "indexed",
    } as unknown as ChangeReport;
    expect(blobUrl(report, "https://github.com/acme/shop/", "a.py", 3)).toBe(
      "https://github.com/acme/shop/blob/head/a.py#L3",
    );
    expect(blobUrl(report, "https://github.com/acme/shop", "a.py", 3, true)).toContain("/blob/base/a.py");
    expect(blobUrl(report, "https://github.com/acme/shop", "b.py", null)).toBe(
      "https://github.com/acme/shop/blob/indexed/b.py",
    );
  });

  it("groups definitions by file with tests last", () => {
    const symbols = [
      symbol({}, { path: "tests/test_a.py", test: true }),
      symbol({ covered: true }, { path: "a.py" }),
      symbol({}, { path: "a.py", name: "g" }),
      symbol({}, { path: "types.ts", kind: "type" }),
      symbol({ change: "removed" }, { path: "a.py", name: "h" }),
    ];
    expect(symbolsByFile(symbols).map((g) => g.path)).toEqual(["a.py", "types.ts", "tests/test_a.py"]);
  });
});
