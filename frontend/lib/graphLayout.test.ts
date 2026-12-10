import { describe, expect, it } from "vitest";
import { buildPreview, colorOfGroup, GROUP_COLORS, OTHER_COLOR } from "./graphLayout";

const moduleOf = (path: string) => path.split("/")[0];

const IMPORTS: [string, string][] = [
  ["api/routes.py", "api/schemas.py"],
  ["api/routes.py", "core/config.py"],
  ["api/schemas.py", "core/config.py"],
  ["worker/tasks.py", "core/config.py"],
  ["worker/tasks.py", "api/schemas.py"],
  ["web/app.ts", "web/api.ts"],
  ["api/routes.py", "api/schemas.py"], // duplicate
  ["api/routes.py", "api/routes.py"], // self-import
];

describe("buildPreview", () => {
  it("draws only real import links, once each, between the most connected files", () => {
    const graph = buildPreview(IMPORTS, moduleOf);
    expect(graph.totalEdges).toBe(6);
    expect(graph.connectedFiles).toBe(6);
    expect(graph.edges).toHaveLength(6);
    const ids = graph.nodes.map((n) => n.id);
    for (const [a, b] of graph.edges) expect(IMPORTS).toContainEqual(expect.arrayContaining([ids[a], ids[b]]));

    const small = buildPreview(IMPORTS, moduleOf, { maxNodes: 3 });
    expect(small.nodes.map((n) => n.id)).toEqual(["api/schemas.py", "core/config.py", "api/routes.py"]);
    expect(small.connectedFiles).toBe(6); // the cut is reported, not hidden
  });

  it("is deterministic and stays inside the box", () => {
    const a = buildPreview(IMPORTS, moduleOf, { width: 300, height: 200 });
    const b = buildPreview(IMPORTS, moduleOf, { width: 300, height: 200 });
    expect(a.nodes).toEqual(b.nodes);
    for (const n of a.nodes) {
      expect(n.x).toBeGreaterThanOrEqual(0);
      expect(n.x).toBeLessThanOrEqual(300);
      expect(n.y).toBeGreaterThanOrEqual(0);
      expect(n.y).toBeLessThanOrEqual(200);
    }
  });

  it("colours the three largest modules and folds the rest into Other", () => {
    const graph = buildPreview(IMPORTS, moduleOf);
    // api and web have two files each, then core (ties broken by name); worker is Other.
    expect(graph.groups).toEqual(["api", "web", "core"]);
    expect(colorOfGroup(graph.groups, graph.groups[0])).toBe(GROUP_COLORS[0]);
    expect(colorOfGroup(graph.groups, "worker")).toBe(OTHER_COLOR);
  });

  it("handles a repository without import links", () => {
    const graph = buildPreview([], moduleOf);
    expect(graph.nodes).toEqual([]);
    expect(graph.totalEdges).toBe(0);
  });
});
