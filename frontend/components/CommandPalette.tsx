"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Repository, SourceFile } from "../lib/api";
import { displayState } from "../lib/format";
import { fuzzyScore } from "../lib/fuzzy";
import { Icon, type IconName } from "./Icon";
import { Kbd, StateDot } from "./ui";

export interface PaletteAction {
  id: string;
  label: string;
  icon: IconName;
  shortcut?: string;
  run: () => void;
  disabled?: boolean;
}

interface Props {
  open: boolean;
  onClose: () => void;
  actions: PaletteAction[];
  repos: Repository[];
  selectedRepoId: string | null;
  files: SourceFile[];
  canAsk: boolean;
  onAsk: (question: string) => void;
  onSelectRepo: (id: string) => void;
  onOpenFile: (path: string) => void;
}

interface Item {
  key: string;
  group: "Ask" | "Actions" | "Repositories" | "Files";
  label: string;
  detail?: string;
  icon: IconName | "dot";
  dotState?: ReturnType<typeof displayState>;
  shortcut?: string;
  run: () => void;
}

const MAX_FILES = 10;

/** ⌘K: jump to files and repositories, run actions, or ask a question. */
export function CommandPalette(props: Props) {
  const { open, onClose, actions, repos, selectedRepoId, files, canAsk, onAsk, onSelectRepo, onOpenFile } = props;
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);

  // Focus before paint, so keys typed straight after ⌘K are not lost.
  useLayoutEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
      input.current?.focus();
    }
  }, [open]);

  const items = useMemo<Item[]>(() => {
    const q = query.trim();
    const out: Item[] = [];
    if (q && canAsk) out.push({ key: "ask", group: "Ask", label: q, icon: "send", detail: "Ask CodeMind", run: () => onAsk(q) });

    const rank = <T,>(list: T[], text: (t: T) => string) =>
      list
        .map((t) => ({ t, s: fuzzyScore(q, text(t)) }))
        .filter((r): r is { t: T; s: number } => r.s !== null)
        .sort((a, b) => b.s - a.s)
        .map((r) => r.t);

    for (const a of rank(actions.filter((a) => !a.disabled), (a) => a.label))
      out.push({ key: `a:${a.id}`, group: "Actions", label: a.label, icon: a.icon, shortcut: a.shortcut, run: a.run });
    for (const r of rank(repos, (r) => r.full_name))
      out.push({
        key: `r:${r.id}`,
        group: "Repositories",
        label: r.full_name,
        detail: r.id === selectedRepoId ? "current" : `${r.file_count} files`,
        icon: "dot",
        dotState: displayState(r),
        run: () => onSelectRepo(r.id),
      });
    if (q)
      for (const f of rank(files, (f) => f.path).slice(0, MAX_FILES))
        out.push({ key: `f:${f.path}`, group: "Files", label: f.path, detail: `${f.line_count.toLocaleString()} lines`, icon: "file", run: () => onOpenFile(f.path) });
    return out;
  }, [query, canAsk, actions, repos, files, selectedRepoId, onAsk, onSelectRepo, onOpenFile]);

  useEffect(() => setCursor(0), [query]);

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${cursor}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [cursor]);

  if (!open) return null;

  function choose(item: Item | undefined) {
    if (!item) return;
    onClose();
    item.run();
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(c + 1, items.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(items[cursor]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  }

  let lastGroup = "";
  return (
    <div className="palette-backdrop" onPointerDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Command palette" onKeyDown={onKeyDown}>
        <div className="palette-input">
          <Icon name="search" size={16} />
          <input
            ref={input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={canAsk ? "Search files, run a command, or ask a question…" : "Search files and commands…"}
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-list"
            aria-activedescendant={items[cursor] ? `palette-${cursor}` : undefined}
            spellCheck={false}
          />
          <Kbd>esc</Kbd>
        </div>
        <ul className="palette-list" id="palette-list" role="listbox" ref={list}>
          {items.length === 0 && <li className="palette-empty">No matches for “{query}”.</li>}
          {items.map((item, i) => {
            const header = item.group !== lastGroup ? item.group : null;
            lastGroup = item.group;
            return (
              <li key={item.key} role="presentation">
                {header && <div className="palette-group">{header}</div>}
                <div
                  id={`palette-${i}`}
                  role="option"
                  aria-selected={i === cursor}
                  data-index={i}
                  className={`palette-item ${i === cursor ? "active" : ""}`}
                  onPointerMove={() => setCursor(i)}
                  onClick={() => choose(item)}
                >
                  {item.icon === "dot" ? (
                    <span className="palette-icon">
                      <StateDot state={item.dotState ?? "pending"} />
                    </span>
                  ) : (
                    <Icon name={item.icon} size={15} className="palette-icon" />
                  )}
                  <span className={`palette-label ${item.group === "Files" || item.group === "Repositories" ? "mono" : ""}`}>
                    {item.label}
                  </span>
                  {item.detail && <span className="palette-detail">{item.detail}</span>}
                  {item.shortcut && <Kbd>{item.shortcut}</Kbd>}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="palette-foot">
          <span>
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd> navigate
          </span>
          <span>
            <Kbd>↵</Kbd> select
          </span>
          <span className="palette-brand">
            <Icon name="logo" size={12} /> CodeMind
          </span>
        </div>
      </div>
    </div>
  );
}
