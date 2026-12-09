import { describe, expect, it } from "vitest";
import { grammarFor, highlightLines } from "./highlight";

describe("highlightLines", () => {
  it("returns one self-contained line per source line", () => {
    const lines = highlightLines('def f():\n    """doc\n    string"""\n    return 1', "python");
    expect(lines).toHaveLength(4);
    for (const line of lines) {
      expect((line.match(/<span/g) ?? []).length).toBe((line.match(/<\/span>/g) ?? []).length);
    }
    expect(lines[0]).toContain("hljs-keyword");
  });

  it("escapes markup in code it cannot highlight", () => {
    expect(highlightLines("<script>alert(1)</script>", "brainfuck")).toEqual(["&lt;script&gt;alert(1)&lt;/script&gt;"]);
  });

  it("maps backend language names to grammars", () => {
    expect(grammarFor("shell")).toBe("bash");
    expect(grammarFor("typescript")).toBe("typescript");
    expect(grammarFor("text")).toBeNull();
  });
});
