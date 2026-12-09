import { describe, expect, it } from "vitest";
import { fuzzyScore } from "./fuzzy";

describe("fuzzyScore", () => {
  it("matches subsequences and rejects the rest", () => {
    expect(fuzzyScore("cpy", "src/click/core.py")).not.toBeNull();
    expect(fuzzyScore("xyz", "src/click/core.py")).toBeNull();
  });

  it("prefers file-name matches and consecutive runs", () => {
    const paths = ["examples/complex/README", "src/click/_compat.py", "src/click/core.py", "docs/core-concepts.md"];
    const ranked = paths
      .map((p) => [p, fuzzyScore("core.py", p)] as const)
      .filter(([, s]) => s !== null)
      .sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0));
    expect(ranked[0][0]).toBe("src/click/core.py");
    // Regression: "core" ranked examples/complex/README (c-o-r-e scattered) above core.py.
    const core = ["examples/complex/README", "src/click/core.py"].sort(
      (a, b) => (fuzzyScore("core", b) ?? 0) - (fuzzyScore("core", a) ?? 0),
    );
    expect(core[0]).toBe("src/click/core.py");
  });
});
