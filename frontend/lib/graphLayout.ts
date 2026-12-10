/**
 * A small, deterministic picture of the dependency graph: the most connected files and the imports
 * between them, laid out by a force simulation with a fixed starting point, so the same commit
 * always draws the same picture. Only real import edges from static analysis are drawn.
 */

export interface PreviewNode {
  id: string; // file path
  group: string; // module
  degree: number;
  x: number;
  y: number;
  r: number;
}

export interface PreviewGraph {
  nodes: PreviewNode[];
  edges: [number, number][];
  /** The modules that get a colour, largest first; the rest are "Other". */
  groups: string[];
  /** Files with at least one import link, before the preview's cut. */
  connectedFiles: number;
  totalEdges: number;
}

/** Categorical slots for the coloured modules (validated: dark surface, all pairs), then "Other". */
export const GROUP_COLORS = ["#338ced", "#e76624", "#00a888"] as const;
export const OTHER_COLOR = "#5f6570";

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

export function buildPreview(
  imports: [string, string][],
  groupOf: (path: string) => string,
  options: { maxNodes?: number; width?: number; height?: number; iterations?: number } = {},
): PreviewGraph {
  const { maxNodes = 48, width = 560, height = 260, iterations = 220 } = options;
  const unique = new Map<string, [string, string]>();
  for (const [a, b] of imports) if (a !== b) unique.set(a < b ? `${a}\n${b}` : `${b}\n${a}`, [a, b]);
  const degree = new Map<string, number>();
  for (const [a, b] of unique.values()) {
    degree.set(a, (degree.get(a) ?? 0) + 1);
    degree.set(b, (degree.get(b) ?? 0) + 1);
  }
  const chosen = [...degree.entries()]
    .sort((x, y) => y[1] - x[1] || (x[0] < y[0] ? -1 : 1))
    .slice(0, maxNodes)
    .map(([id]) => id);
  const index = new Map(chosen.map((id, i) => [id, i]));
  const edges: [number, number][] = [];
  for (const [a, b] of unique.values()) {
    const i = index.get(a);
    const j = index.get(b);
    if (i !== undefined && j !== undefined) edges.push([i, j]);
  }

  const counts = new Map<string, number>();
  for (const id of chosen) counts.set(groupOf(id), (counts.get(groupOf(id)) ?? 0) + 1);
  const groups = [...counts.entries()]
    .sort((x, y) => y[1] - x[1] || (x[0] < y[0] ? -1 : 1))
    .slice(0, GROUP_COLORS.length)
    .map(([g]) => g);

  // Fruchterman-Reingold from a fixed, hash-based start.
  const n = chosen.length;
  const area = width * height;
  const k = Math.sqrt(area / Math.max(n, 1)) * 0.75;
  const pos = chosen.map((id) => {
    const angle = hash(id) * Math.PI * 2;
    const radius = 0.25 + hash(`${id}#r`) * 0.25;
    return { x: width / 2 + Math.cos(angle) * radius * width, y: height / 2 + Math.sin(angle) * radius * height };
  });
  let temperature = width / 8;
  for (let step = 0; step < iterations; step++) {
    const dx = new Float64Array(n);
    const dy = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let ex = pos[i].x - pos[j].x;
        let ey = pos[i].y - pos[j].y;
        let d = Math.hypot(ex, ey);
        if (d < 0.01) {
          ex = 0.01;
          ey = 0;
          d = 0.01;
        }
        const force = (k * k) / d;
        dx[i] += (ex / d) * force;
        dy[i] += (ey / d) * force;
        dx[j] -= (ex / d) * force;
        dy[j] -= (ey / d) * force;
      }
    }
    for (const [i, j] of edges) {
      const ex = pos[i].x - pos[j].x;
      const ey = pos[i].y - pos[j].y;
      const d = Math.max(Math.hypot(ex, ey), 0.01);
      const force = (d * d) / k;
      dx[i] -= (ex / d) * force;
      dy[i] -= (ey / d) * force;
      dx[j] += (ex / d) * force;
      dy[j] += (ey / d) * force;
    }
    for (let i = 0; i < n; i++) {
      // A gentle pull to the centre keeps disconnected parts on screen.
      dx[i] += (width / 2 - pos[i].x) * 0.02 * k;
      dy[i] += (height / 2 - pos[i].y) * 0.02 * k;
      const d = Math.max(Math.hypot(dx[i], dy[i]), 0.01);
      pos[i].x += (dx[i] / d) * Math.min(d, temperature);
      pos[i].y += (dy[i] / d) * Math.min(d, temperature);
    }
    temperature *= 0.97;
  }

  // Fit into the box with a margin for the largest dots.
  const margin = 14;
  const xs = pos.map((p) => p.x);
  const ys = pos.map((p) => p.y);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const scale = Math.min(
    (width - 2 * margin) / Math.max(maxX - minX, 1),
    (height - 2 * margin) / Math.max(maxY - minY, 1),
  );
  const offsetX = (width - (maxX - minX) * scale) / 2;
  const offsetY = (height - (maxY - minY) * scale) / 2;
  const nodes = chosen.map((id, i) => {
    const d = degree.get(id) ?? 0;
    return {
      id,
      group: groupOf(id),
      degree: d,
      x: n === 1 ? width / 2 : offsetX + (pos[i].x - minX) * scale,
      y: n === 1 ? height / 2 : offsetY + (pos[i].y - minY) * scale,
      r: Math.min(4 + Math.sqrt(d) * 1.3, 10),
    };
  });
  return { nodes, edges, groups, connectedFiles: degree.size, totalEdges: unique.size };
}

export function colorOfGroup(groups: string[], group: string): string {
  const i = groups.indexOf(group);
  return i === -1 ? OTHER_COLOR : GROUP_COLORS[i];
}
