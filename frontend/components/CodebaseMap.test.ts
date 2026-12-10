import { describe, expect, it } from "vitest";
import type { SourceFile } from "../lib/api";
import { layoutGroups } from "./CodebaseMap";

const file = (path: string, lines: number) =>
  ({ path, line_count: lines, language: "python" }) as SourceFile;

describe("layoutGroups", () => {
  const groups = [
    {
      name: "backend",
      files: [file("backend/a.py", 600), file("backend/b.py", 200)],
      lines: 800,
    },
    {
      name: "frontend",
      files: [file("frontend/x.ts", 300), file("frontend/y.ts", 100)],
      lines: 400,
    },
    { name: "docs", files: [file("docs/r.md", 50)], lines: 50 },
  ];
  const layout = layoutGroups(groups, { x: 0, y: 0, w: 800, h: 400 });

  it("keeps every file, inside its own group", () => {
    expect(
      layout.flatMap((g) => g.tiles.map((t) => t.item.path)).sort(),
    ).toEqual(groups.flatMap((g) => g.files.map((f) => f.path)).sort());
    for (const { group, tiles } of layout) {
      for (const t of tiles) {
        expect(t.x).toBeGreaterThanOrEqual(group.x);
        expect(t.y).toBeGreaterThanOrEqual(group.y);
        expect(t.x + t.w).toBeLessThanOrEqual(group.x + group.w + 0.001);
        expect(t.y + t.h).toBeLessThanOrEqual(group.y + group.h + 0.001);
      }
    }
  });

  it("sizes groups by lines and never overlaps them", () => {
    const area = (name: string) => {
      const g = layout.find((l) => l.group.item.name === name)!.group;
      return g.w * g.h;
    };
    expect(area("backend") / area("frontend")).toBeCloseTo(2, 1);
    const rects = layout.map((l) => l.group);
    for (const a of rects)
      for (const b of rects)
        if (a !== b) {
          const overlap =
            Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
            Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
          expect(overlap).toBeLessThan(0.01);
        }
  });

  it("labels only groups with room for a label", () => {
    expect(layout.find((l) => l.group.item.name === "backend")!.labelled).toBe(
      true,
    );
  });
});
