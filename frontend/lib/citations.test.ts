import { describe, expect, it } from "vitest";
import type { Citation } from "./api";
import { findSupportingCitation, linkifyCitations, refFromHref } from "./citations";

const citation = (path: string, start: number, end: number): Citation => ({
  path,
  start_line: start,
  end_line: end,
  score: 0.5,
  snippet: "",
  url: null,
});

describe("linkifyCitations", () => {
  it("turns inline references into cite links", () => {
    expect(linkifyCitations("See [src/auth.py:12-20].")).toBe(
      "See [src/auth.py:12-20](#cite:src%2Fauth.py:12-20).",
    );
  });

  it("accepts single lines, L-prefixes and en dashes", () => {
    expect(linkifyCitations("[a.ts:7]")).toBe("[a.ts:7-7](#cite:a.ts:7-7)");
    expect(linkifyCitations("[a.ts:L3-L9]")).toBe("[a.ts:3-9](#cite:a.ts:3-9)");
    expect(linkifyCitations("[a.ts:3–9]")).toBe("[a.ts:3-9](#cite:a.ts:3-9)");
  });

  it("accepts the non-breaking hyphen gpt-oss writes in line ranges", () => {
    expect(linkifyCitations("[src/s.py:211\u2011218]")).toBe("[src/s.py:211-218](#cite:src%2Fs.py:211-218)");
  });

  it("leaves code blocks, inline code and existing links alone", () => {
    const fenced = "```py\nx = d[key:1]\nprint([a.py:1-2])\n```";
    expect(linkifyCitations(fenced)).toBe(fenced);
    expect(linkifyCitations("`[a.py:1-2]`")).toBe("`[a.py:1-2]`");
    expect(linkifyCitations("[a.py:1-2](https://example.com)")).toBe("[a.py:1-2](https://example.com)");
  });

  it("ignores bracketed text that is not a file reference", () => {
    expect(linkifyCitations("an array [1, 2] or [note]")).toBe("an array [1, 2] or [note]");
  });
});

describe("refFromHref", () => {
  it("round-trips paths with special characters", () => {
    const md = linkifyCitations("[src/my file#1.py:4-5]".replace(" ", "_"));
    const href = /\((#cite:[^)]+)\)/.exec(md)?.[1];
    expect(refFromHref(href)).toEqual({ path: "src/my_file#1.py", start: 4, end: 5 });
  });

  it("returns null for ordinary links", () => {
    expect(refFromHref("https://github.com")).toBeNull();
    expect(refFromHref(undefined)).toBeNull();
  });
});

describe("findSupportingCitation", () => {
  const citations = [citation("src/db.py", 1, 40), citation("src/auth.py", 30, 80)];

  it("matches the same file with overlapping lines", () => {
    expect(findSupportingCitation({ path: "src/auth.py", start: 75, end: 90 }, citations)).toBe(1);
  });

  it("rejects references outside every retrieved range", () => {
    expect(findSupportingCitation({ path: "src/auth.py", start: 81, end: 90 }, citations)).toBe(-1);
    expect(findSupportingCitation({ path: "src/other.py", start: 1, end: 5 }, citations)).toBe(-1);
  });
});
