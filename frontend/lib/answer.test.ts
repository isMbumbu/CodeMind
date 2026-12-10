import { describe, expect, it } from "vitest";
import { countReferences, isStructured, splitSections } from "./answer";

describe("splitSections", () => {
  it("splits the structured answer into typed sections", () => {
    const text = [
      "## Findings",
      "- Login hashes passwords [src/auth.py:3-9]",
      "## Explanation",
      "It compares hashes.",
      "## Recommendations",
      "- Use a constant-time compare.",
      "## Not shown in the excerpts",
      "Session handling.",
    ].join("\n");
    const sections = splitSections(text);
    expect(sections.map((s) => s.kind)).toEqual(["findings", "explanation", "recommendations", "gaps"]);
    expect(sections[0].body).toBe("- Login hashes passwords [src/auth.py:3-9]");
    expect(isStructured(sections)).toBe(true);
  });

  it("keeps text before the first heading and unknown headings", () => {
    const sections = splitSections("Short intro.\n\n## **Findings**\n- a\n## Caveats\nb");
    expect(sections).toEqual([
      { kind: "other", title: null, body: "Short intro." },
      { kind: "findings", title: "**Findings**", body: "- a" },
      { kind: "other", title: "Caveats", body: "b" },
    ]);
  });

  it("ignores headings inside code blocks", () => {
    const sections = splitSections("## Findings\n```md\n## Explanation\n```\ndone");
    expect(sections).toHaveLength(1);
    expect(sections[0].body).toContain("## Explanation");
  });

  it("treats an answer without sections as one plain section", () => {
    const sections = splitSections("I couldn't find relevant code.");
    expect(sections).toEqual([{ kind: "other", title: null, body: "I couldn't find relevant code." }]);
    expect(isStructured(sections)).toBe(false);
  });

  it("recognises a Risks section and evidence as an explanation", () => {
    const kinds = splitSections("## Risks\n- a\n## Evidence\nb").map((s) => s.kind);
    expect(kinds).toEqual(["risks", "explanation"]);
  });
});

describe("countReferences", () => {
  it("counts citations outside code blocks only", () => {
    expect(countReferences("See [src/a.py:1-4] and [b.ts:9].\n```\nx[c.py:1-2]\n```")).toBe(2);
    expect(countReferences("No citations [here].")).toBe(0);
  });
});

