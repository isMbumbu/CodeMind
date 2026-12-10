import { describe, expect, it } from "vitest";
import type { CodeNode, Finding, ImpactNode } from "./api";
import { groupByDepth, groupFindings, moduleDependencies, nodeBadge, nodeWhere, packageOf } from "./code";

const node = (over: Partial<CodeNode> = {}): CodeNode => ({
  key: "sym:a.py#f",
  type: "symbol",
  name: "f",
  kind: "function",
  path: "src/a.py",
  line: 3,
  end_line: 9,
  signature: null,
  test: false,
  ...over,
});

const impactNode = (key: string, depth: number): ImpactNode => ({
  node: node({ key }),
  depth,
  confidence: "confirmed",
  via: "x",
  evidence: { path: "a.py", line: 1, kind: "calls", detail: null },
});

describe("code graph helpers", () => {
  it("labels nodes by kind", () => {
    expect(nodeBadge(node())).toBe("fn");
    expect(nodeBadge(node({ type: "route" }))).toBe("API");
    expect(nodeBadge(node({ kind: "model" }))).toBe("model");
    expect(nodeWhere(node())).toBe("a.py:3");
    expect(nodeWhere(node({ path: null }))).toBeNull();
  });

  it("groups dependents by distance, direct first", () => {
    const groups = groupByDepth([impactNode("b", 2), impactNode("a", 1), impactNode("c", 2)]);
    expect(groups.map((g) => [g.label, g.items.length])).toEqual([
      ["Direct", 1],
      ["2 steps away", 2],
    ]);
  });

  it("rolls file imports up to module dependencies", () => {
    const moduleOf = (p: string) => p.split("/")[0];
    const deps = moduleDependencies(
      [
        ["web/a.ts", "lib/x.ts"],
        ["web/b.ts", "lib/y.ts"],
        ["web/a.ts", "web/b.ts"],
        ["api/m.py", "lib/x.ts"],
      ],
      moduleOf,
    );
    expect(deps).toEqual([
      { from: "web", to: "lib", imports: 2 },
      { from: "api", to: "lib", imports: 1 },
    ]);
  });

  it("names a file's package by its directory, at most three levels deep", () => {
    expect(packageOf("backend/app/api/routes/code.py")).toBe("backend/app/api");
    expect(packageOf("frontend/components/X.tsx")).toBe("frontend/components");
    expect(packageOf("setup.py")).toBe("(root)");
  });

  it("orders findings with structural problems first and drops empty groups", () => {
    const f = (kind: Finding["kind"]): Finding => ({
      kind,
      confidence: "confirmed",
      message: "",
      nodes: [],
      path: null,
      line: null,
    });
    expect(groupFindings([f("unused"), f("cycle"), f("untested")]).map((g) => g.kind)).toEqual([
      "cycle",
      "untested",
      "unused",
    ]);
  });
});
