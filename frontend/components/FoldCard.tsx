"use client";

import { useEffect, useId, useState, type ReactNode } from "react";
import { Icon } from "./Icon";

const KEY = "codemind.folded";

function foldedIds(): string[] {
  try {
    return JSON.parse(window.localStorage.getItem(KEY) ?? "[]") as string[];
  } catch {
    return [];
  }
}

interface Props {
  /** Stable id: which cards are folded is remembered across visits. */
  id: string;
  title: string;
  label?: string;
  meta?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** A card whose body folds away from its header (chevron ⌃ open, ⌄ folded). */
export function FoldCard({
  id,
  title,
  label,
  meta,
  className = "",
  children,
}: Props) {
  const [open, setOpen] = useState(true);
  const bodyId = useId();

  // Read after mount so the server render and the first client render agree.
  useEffect(() => setOpen(!foldedIds().includes(id)), [id]);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    try {
      const rest = foldedIds().filter((x) => x !== id);
      window.localStorage.setItem(
        KEY,
        JSON.stringify(next ? rest : [...rest, id]),
      );
    } catch {
      // storage unavailable: the card still folds for this visit
    }
  };

  return (
    <section
      className={`card fold-card ${open ? "" : "is-folded"} ${className}`}
      aria-label={label ?? title}
    >
      <header className="card-head">
        <button
          type="button"
          className="fold-toggle"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={toggle}
        >
          <Icon name="chevronRight" size={12} className="fold-chevron" />
          <h3>{title}</h3>
        </button>
        {meta && <span className="card-meta">{meta}</span>}
      </header>
      <div id={bodyId} className="fold-body" hidden={!open}>
        {children}
      </div>
    </section>
  );
}
