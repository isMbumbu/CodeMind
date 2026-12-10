"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";

export interface PaneLimits {
  min: number;
  max: number;
  initial: number;
}

/** Keep a pane within its limits and leave the centre column at least `minCentre` wide. */
export function clampWidth(
  width: number,
  limits: PaneLimits,
  available = Infinity,
  minCentre = 0,
): number {
  const max = Math.min(limits.max, available - minCentre);
  return Math.round(Math.max(limits.min, Math.min(width, max)));
}

/** A pane width remembered in localStorage (read after mount so server and client render agree). */
export function useStoredWidth(key: string, limits: PaneLimits) {
  const [width, setWidth] = useState(limits.initial);
  useEffect(() => {
    const stored = Number(window.localStorage.getItem(key));
    if (stored) setWidth(clampWidth(stored, limits));
    // limits are constants defined by the caller
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const save = useCallback(
    (next: number) => {
      setWidth(next);
      try {
        window.localStorage.setItem(key, String(next));
      } catch {
        // storage unavailable: the width still applies for this session
      }
    },
    [key],
  );
  return [width, save] as const;
}

const STEP = 16;

interface Props {
  /** Which edge of the layout the pane sits on: dragging measures from that edge. */
  side: "left" | "right";
  label: string;
  width: number;
  limits: PaneLimits;
  /** Width the other columns need (the centre's minimum plus the opposite pane). */
  reserved: () => number;
  onChange: (width: number) => void;
  className?: string;
}

/**
 * A vertical splitter between two columns: drag it, use the arrow keys when focused (Shift for
 * bigger steps, Home/End for the limits), or double-click to restore the default width.
 */
export function PaneResizer({
  side,
  label,
  width,
  limits,
  reserved,
  onChange,
  className = "",
}: Props) {
  const handle = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);

  const apply = useCallback(
    (next: number) =>
      onChange(clampWidth(next, limits, window.innerWidth - reserved())),
    [limits, onChange, reserved],
  );

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.current?.setPointerCapture(e.pointerId);
    setDragging(true);
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    apply(side === "left" ? e.clientX : window.innerWidth - e.clientX);
  };
  const stop = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    handle.current?.releasePointerCapture(e.pointerId);
    setDragging(false);
  };

  useEffect(() => {
    if (!dragging) return;
    document.body.classList.add("is-resizing");
    return () => document.body.classList.remove("is-resizing");
  }, [dragging]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? STEP * 4 : STEP;
    const grow = side === "left" ? "ArrowRight" : "ArrowLeft";
    const shrink = side === "left" ? "ArrowLeft" : "ArrowRight";
    let next: number | null = null;
    if (e.key === grow) next = width + step;
    else if (e.key === shrink) next = width - step;
    else if (e.key === "Home") next = limits.min;
    else if (e.key === "End") next = limits.max;
    if (next === null) return;
    e.preventDefault();
    apply(next);
  };

  return (
    <div
      ref={handle}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={limits.min}
      aria-valuemax={limits.max}
      tabIndex={0}
      title={`${label} · drag, or double-click to reset`}
      className={`pane-resizer pane-resizer-${side} ${dragging ? "is-dragging" : ""} ${className}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={() => apply(limits.initial)}
      onKeyDown={onKeyDown}
    />
  );
}
