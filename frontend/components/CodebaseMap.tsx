"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { SourceFile } from "../lib/api";
import { squarify, type Rect, type Tile } from "../lib/treemap";

interface Props {
  files: SourceFile[];
  colorOf: (language: string) => string;
  onOpen: (path: string) => void;
  /** Group tiles by module (e.g. top-level directory); without it the map is flat. */
  groupOf?: (path: string) => string;
  onOpenGroup?: (group: string) => void;
}

export interface Group {
  name: string;
  files: SourceFile[];
  lines: number;
}

const HEADER = 20; // px reserved for a group's label when the group is big enough to show it
const GAP = 2;

export interface GroupLayout {
  group: Tile<Group>;
  labelled: boolean;
  tiles: Tile<SourceFile>[];
}

/** Two-level squarified layout: groups by total lines, then files inside each group. */
export function layoutGroups(groups: Group[], bounds: Rect): GroupLayout[] {
  return squarify(groups, (g) => g.lines, bounds).map((group) => {
    const labelled = group.w > 70 && group.h > HEADER + 24;
    const inner: Rect = {
      x: group.x + GAP,
      y: group.y + (labelled ? HEADER : GAP),
      w: Math.max(0, group.w - 2 * GAP),
      h: Math.max(0, group.h - (labelled ? HEADER : GAP) - GAP),
    };
    return {
      group,
      labelled,
      tiles: squarify(group.item.files, (f) => f.line_count, inner),
    };
  });
}

/**
 * Every indexed file as a tile sized by its line count and coloured by language, grouped by
 * module so the shape of the codebase is visible before any single file.
 */
export function CodebaseMap({
  files,
  colorOf,
  onOpen,
  groupOf,
  onOpenGroup,
}: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [hover, setHover] = useState<SourceFile | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) =>
      setSize({
        w: Math.floor(entry.contentRect.width),
        h: Math.floor(entry.contentRect.height),
      }),
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const layout = useMemo(() => {
    const byGroup = new Map<string, SourceFile[]>();
    for (const f of files) {
      const key = groupOf ? groupOf(f.path) : "";
      byGroup.set(key, [...(byGroup.get(key) ?? []), f]);
    }
    const groups = [...byGroup].map(([name, members]) => ({
      name,
      files: members,
      lines: members.reduce((sum, f) => sum + f.line_count, 0),
    }));
    return layoutGroups(groups, { x: 0, y: 0, w: size.w, h: size.h });
  }, [files, groupOf, size]);

  return (
    <div className="cmap">
      <div
        className="cmap-canvas"
        ref={box}
        role="img"
        aria-label={`Treemap of ${files.length} indexed files sized by line count`}
      >
        {groupOf &&
          layout.map(({ group, labelled }) => (
            <div
              key={group.item.name}
              className="cmap-group"
              style={{
                left: group.x,
                top: group.y,
                width: group.w,
                height: group.h,
              }}
            >
              {labelled && (
                <button
                  type="button"
                  className="cmap-group-label"
                  onClick={() => onOpenGroup?.(group.item.name)}
                  title={`${group.item.name}: ${group.item.files.length} files, ${group.item.lines.toLocaleString()} lines`}
                  tabIndex={-1}
                >
                  <span>{group.item.name}</span>
                  <span className="cmap-group-meta">
                    {group.item.lines.toLocaleString()}
                  </span>
                </button>
              )}
            </div>
          ))}
        {layout.flatMap(({ tiles }) =>
          tiles.map((t) => {
            const name = t.item.path.split("/").pop();
            const showLabel = t.w > 52 && t.h > 18;
            return (
              <button
                type="button"
                key={t.item.path}
                className="cmap-tile"
                style={{
                  left: t.x,
                  top: t.y,
                  width: t.w,
                  height: t.h,
                  ["--tile" as string]: colorOf(t.item.language),
                }}
                onClick={() => onOpen(t.item.path)}
                onPointerEnter={() => setHover(t.item)}
                onPointerLeave={() =>
                  setHover((h) => (h === t.item ? null : h))
                }
                onFocus={() => setHover(t.item)}
                aria-label={`${t.item.path}, ${t.item.line_count} lines`}
                tabIndex={-1}
              >
                {showLabel && <span>{name}</span>}
              </button>
            );
          }),
        )}
      </div>
      <div className="cmap-readout mono" aria-live="polite">
        {hover ? (
          <>
            <span className="cmap-path">{hover.path}</span>
            <span>{hover.language}</span>
            <span>{hover.line_count.toLocaleString()} lines</span>
          </>
        ) : (
          <span className="muted">
            Hover a tile to inspect a file · click a tile to open it, a module
            name to explore it
          </span>
        )}
      </div>
    </div>
  );
}
