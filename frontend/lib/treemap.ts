/** Squarified treemap layout (Bruls, Huizing & van Wijk): rectangles with near-square aspect ratios. */

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Tile<T> extends Rect {
  item: T;
}

function worst(row: number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  const max = Math.max(...row);
  const min = Math.min(...row);
  return Math.max((side * side * max) / (sum * sum), (sum * sum) / (side * side * min));
}

/**
 * Lay out items with positive weights inside `bounds`. Areas are proportional to weight; items
 * with zero weight are dropped.
 */
export function squarify<T>(items: T[], weight: (item: T) => number, bounds: Rect): Tile<T>[] {
  const total = items.reduce((sum, i) => sum + Math.max(0, weight(i)), 0);
  if (total <= 0 || bounds.w <= 0 || bounds.h <= 0) return [];
  const scale = (bounds.w * bounds.h) / total;
  const queue = items
    .filter((i) => weight(i) > 0)
    .map((item) => ({ item, area: weight(item) * scale }))
    .sort((a, b) => b.area - a.area);

  const tiles: Tile<T>[] = [];
  let free = { ...bounds };
  let row: typeof queue = [];

  const layoutRow = () => {
    const area = row.reduce((s, r) => s + r.area, 0);
    const horizontal = free.w >= free.h; // lay the row along the short side
    if (horizontal) {
      const width = area / free.h;
      let y = free.y;
      for (const r of row) {
        const h = r.area / width;
        tiles.push({ item: r.item, x: free.x, y, w: width, h });
        y += h;
      }
      free = { x: free.x + width, y: free.y, w: free.w - width, h: free.h };
    } else {
      const height = area / free.w;
      let x = free.x;
      for (const r of row) {
        const w = r.area / height;
        tiles.push({ item: r.item, x, y: free.y, w, h: height });
        x += w;
      }
      free = { x: free.x, y: free.y + height, w: free.w, h: free.h - height };
    }
    row = [];
  };

  for (const next of queue) {
    const side = Math.min(free.w, free.h);
    const areas = row.map((r) => r.area);
    if (row.length === 0 || worst([...areas, next.area], side) <= worst(areas, side)) {
      row.push(next);
    } else {
      layoutRow();
      row.push(next);
    }
  }
  if (row.length) layoutRow();
  return tiles;
}
