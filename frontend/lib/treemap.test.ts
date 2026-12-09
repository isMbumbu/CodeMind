import { describe, expect, it } from "vitest";
import { squarify } from "./treemap";

describe("squarify", () => {
  const bounds = { x: 0, y: 0, w: 600, h: 400 };

  it("fills the bounds with areas proportional to weight", () => {
    const weights = [600, 300, 200, 100, 50, 25, 25];
    const tiles = squarify(weights, (w) => w, bounds);
    expect(tiles).toHaveLength(weights.length);
    const total = weights.reduce((a, b) => a + b, 0);
    for (const t of tiles) {
      expect(t.w * t.h).toBeCloseTo((t.item / total) * 600 * 400, 3);
      expect(t.x).toBeGreaterThanOrEqual(-1e-9);
      expect(t.y).toBeGreaterThanOrEqual(-1e-9);
      expect(t.x + t.w).toBeLessThanOrEqual(600 + 1e-6);
      expect(t.y + t.h).toBeLessThanOrEqual(400 + 1e-6);
    }
  });

  it("drops empty items and handles no data", () => {
    expect(squarify([0, 5], (w) => w, bounds)).toHaveLength(1);
    expect(squarify([], (w: number) => w, bounds)).toEqual([]);
  });
});
