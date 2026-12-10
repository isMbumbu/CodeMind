"use client";

import { useMemo, useState } from "react";
import type { FilesState } from "../hooks/useRepoFiles";
import { isTestPath, moduleOf } from "../lib/analysis";
import { fuzzyScore } from "../lib/fuzzy";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

interface Props {
  files: FilesState;
  target: string | null;
  onTarget: (path: string | null) => void;
  onOpenFile: (path: string) => void;
  onAsk: (question: string) => void;
}

const stem = (path: string) => (path.split("/").pop() ?? path).replace(/\.[^.]+$/, "");

/**
 * Change impact. Verified impact (callers, upstream dependencies, affected entry points) needs the
 * dependency graph from static analysis, which is not built yet; this view says so instead of
 * guessing. What it offers today is labelled for what it is: tests whose file name matches the
 * target (a naming convention, not a proven link) and a retrieval-based question to CodeMind.
 */
export function ImpactView({ files, target, onTarget, onOpenFile, onAsk }: Props) {
  const [query, setQuery] = useState("");
  const list = files.status === "loaded" ? files.files : null;
  const matches = useMemo(() => {
    if (!list || !query.trim()) return [];
    return list
      .map((f) => ({ f, score: fuzzyScore(query.trim(), f.path) }))
      .filter((m): m is { f: (typeof list)[number]; score: number } => m.score !== null)
      .sort((a, b) => b.score - a.score)
      .slice(0, 8)
      .map((m) => m.f);
  }, [list, query]);

  if (!list)
    return (
      <div className="view impact">{files.status === "error" ? <p>{files.message}</p> : <Skeleton height={200} />}</div>
    );

  const file = list.find((f) => f.path === target) ?? null;
  const namedTests = file
    ? list.filter(
        (f) =>
          isTestPath(f.path) &&
          f.path !== file.path &&
          stem(f.path).replace(/^test_|_test$|\.(test|spec)$/g, "") === stem(file.path),
      )
    : [];
  const sameModule = file
    ? list.filter((f) => moduleOf(f.path) === moduleOf(file.path) && f.path !== file.path).length
    : 0;

  return (
    <div className="view impact">
      <header className="impact-head">
        <h2>Change impact</h2>
        <p className="muted">Choose a file you plan to change.</p>
        <div className="impact-search">
          <Icon name="search" size={15} />
          <input
            type="search"
            placeholder="Search files, e.g. core.py"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search files to analyse"
          />
        </div>
        {matches.length > 0 && (
          <ul className="impact-results" role="listbox" aria-label="Matching files">
            {matches.map((f) => (
              <li key={f.path}>
                <button
                  type="button"
                  role="option"
                  aria-selected={f.path === target}
                  className="list-row"
                  onClick={() => {
                    onTarget(f.path);
                    setQuery("");
                  }}
                >
                  <Icon name="file" size={13} />
                  <code className="path">{f.path}</code>
                  <span className="list-end muted small">{f.line_count.toLocaleString()} lines</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </header>

      {file && (
        <div className="impact-body">
          <section className="card impact-target">
            <header className="card-head">
              <h3>Target</h3>
              <button type="button" className="text-link small" onClick={() => onOpenFile(file.path)}>
                Open file →
              </button>
            </header>
            <div className="pad">
              <code className="impact-path">{file.path}</code>
              <p className="muted small">
                {file.language} · {file.line_count.toLocaleString()} lines · module <code>{moduleOf(file.path)}</code> (
                {sameModule} other files)
              </p>
            </div>
          </section>

          <section className="card">
            <header className="card-head">
              <h3>Verified impact</h3>
              <span className="tag tag-pending">requires static analysis</span>
            </header>
            <div className="pad impact-pending">
              <p>
                Direct callers, upstream dependencies, affected modules and API entry points will be listed here from
                the parsed call and import graph, each marked <b>verified</b> or <b>inferred</b>. That engine is the
                next stage of CodeMind; until it exists this section stays empty rather than guessing.
              </p>
            </div>
          </section>

          <section className="card">
            <header className="card-head">
              <h3>Tests matching by name</h3>
              <span className="card-meta">naming convention · not a proven link</span>
            </header>
            {namedTests.length === 0 ? (
              <p className="pad muted small">
                No test file is named after <code>{stem(file.path)}</code>. Tests may still exercise it indirectly.
              </p>
            ) : (
              <ul className="list">
                {namedTests.map((t) => (
                  <li key={t.path}>
                    <button type="button" className="list-row" onClick={() => onOpenFile(t.path)}>
                      <Icon name="check" size={13} />
                      <code className="path">{t.path}</code>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card">
            <header className="card-head">
              <h3>Investigate with CodeMind</h3>
              <span className="card-meta">answers cite file:line, from retrieval</span>
            </header>
            <div className="impact-asks">
              {[
                `What code uses or depends on ${file.path}?`,
                `What would break if I changed the public functions in ${file.path}?`,
                `Which tests cover the behaviour in ${file.path}?`,
              ].map((q) => (
                <button type="button" key={q} className="ask-row" onClick={() => onAsk(q)}>
                  <Icon name="chat" size={13} />
                  <span>{q}</span>
                </button>
              ))}
            </div>
          </section>
        </div>
      )}

      {!file && (
        <div className="impact-empty muted">
          <Icon name="impact" size={22} />
          <p>Pick a file to see what is known about the impact of changing it.</p>
        </div>
      )}
    </div>
  );
}
