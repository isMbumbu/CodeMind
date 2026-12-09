"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { SourceFile } from "../lib/api";
import { squarify } from "../lib/treemap";

interface Props {
  files: SourceFile[];
  colorOf: (language: string) => string;
  onOpen: (path: string) => void;
}

/** Every indexed file as a tile sized by its line count and coloured by language. */
export function CodebaseMap({ files, colorOf, onOpen }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [hover, setHover] = useState<SourceFile | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) =>
      setSize({ w: Math.floor(entry.contentRect.width), h: Math.floor(entry.contentRect.height) }),
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const tiles = useMemo(
    () => squarify(files, (f) => f.line_count, { x: 0, y: 0, w: size.w, h: size.h }),
    [files, size],
  );

  return (
    <div className="cmap">
      <div className="cmap-canvas" ref={box} role="img" aria-label={`Treemap of ${files.length} indexed files sized by line count`}>
        {tiles.map((t) => {
          const name = t.item.path.split("/").pop();
          const showLabel = t.w > 64 && t.h > 22;
          return (
            <button
              type="button"
              key={t.item.path}
              className="cmap-tile"
              style={{ left: t.x, top: t.y, width: t.w, height: t.h, ["--tile" as string]: colorOf(t.item.language) }}
              onClick={() => onOpen(t.item.path)}
              onPointerEnter={() => setHover(t.item)}
              onPointerLeave={() => setHover((h) => (h === t.item ? null : h))}
              onFocus={() => setHover(t.item)}
              aria-label={`${t.item.path}, ${t.item.line_count} lines`}
              tabIndex={-1}
            >
              {showLabel && <span>{name}</span>}
            </button>
          );
        })}
      </div>
      <div className="cmap-readout mono" aria-live="polite">
        {hover ? (
          <>
            <span className="cmap-path">{hover.path}</span>
            <span>{hover.language}</span>
            <span>{hover.line_count.toLocaleString()} lines</span>
          </>
        ) : (
          <span className="muted">Hover a tile to inspect a file · click to open it</span>
        )}
      </div>
    </div>
  );
}
