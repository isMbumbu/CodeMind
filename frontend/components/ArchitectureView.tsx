"use client";

import { useMemo } from "react";
import type { FilesState } from "../hooks/useRepoFiles";
import { conventionalEntryPoints, isTestPath, moduleOf, summarizeModules, type ModuleSummary } from "../lib/analysis";
import type { Repository } from "../lib/api";
import { LANGUAGE_COLORS } from "./OverviewView";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

interface Props {
  repo: Repository;
  files: FilesState;
  module: string | null;
  onSelectModule: (module: string | null) => void;
  onOpenFile: (path: string) => void;
  onAsk: (question: string) => void;
}

/**
 * Structure of the indexed repository. Relationships between modules are not drawn yet: they
 * come from static analysis (imports and calls), which is a separate stage. Until then this view
 * shows only what the index proves: modules, their files, sizes, tests and entry-point files.
 */
export function ArchitectureView({ repo, files, module, onSelectModule, onOpenFile, onAsk }: Props) {
  const loadedFiles = files.status === "loaded" ? files.files : null;
  const modules = useMemo(() => (loadedFiles ? summarizeModules(loadedFiles) : null), [loadedFiles]);
  const languages = useMemo(() => {
    const order = new Map<string, number>();
    for (const f of loadedFiles ?? []) order.set(f.language, (order.get(f.language) ?? 0) + f.line_count);
    return [...order.entries()].sort((a, b) => b[1] - a[1]).map(([l]) => l);
  }, [loadedFiles]);
  const colorOf = (language: string) => LANGUAGE_COLORS[Math.min(languages.indexOf(language), 6)] ?? LANGUAGE_COLORS[6];

  if (!loadedFiles || !modules) {
    return (
      <div className="view arch">
        {files.status === "error" ? <p className="muted">{files.message}</p> : <Skeleton height={320} />}
      </div>
    );
  }

  const current: ModuleSummary | null = modules.find((m) => m.name === module) ?? null;
  const members = current ? loadedFiles.filter((f) => moduleOf(f.path) === current.name) : [];
  const largest = [...members].sort((a, b) => b.line_count - a.line_count).slice(0, 8);
  const tests = members.filter((f) => isTestPath(f.path));
  const entries = conventionalEntryPoints(members);
  const maxLines = modules[0]?.lines || 1;

  return (
    <div className="view arch">
      <aside className="arch-modules" aria-label="Modules">
        <div className="arch-list-head">
          <span>Modules</span>
          <span className="muted num">{modules.length}</span>
        </div>
        <ul>
          {modules.map((m) => (
            <li key={m.name}>
              <button
                type="button"
                className={`arch-mod ${m.name === current?.name ? "active" : ""}`}
                aria-current={m.name === current?.name}
                onClick={() => onSelectModule(m.name)}
              >
                <span className="swatch" style={{ background: colorOf(m.mainLanguage) }} aria-hidden="true" />
                <code className="arch-mod-name">{m.name}</code>
                <span className={`tag tag-${m.kind}`}>{m.kind}</span>
                <span className="arch-mod-bar" aria-hidden="true">
                  <span style={{ width: `${(m.lines / maxLines) * 100}%` }} />
                </span>
                <span className="num muted arch-mod-lines">{m.lines.toLocaleString()}</span>
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="arch-detail">
        {!current ? (
          <div className="arch-intro">
            <h2>Architecture</h2>
            <p className="muted">
              {repo.full_name} has <b>{modules.filter((m) => m.kind === "source").length}</b> source modules,{" "}
              <b>{modules.filter((m) => m.kind === "tests").length}</b> test modules and{" "}
              <b>{modules.filter((m) => m.kind === "docs" || m.kind === "config").length}</b> documentation or
              configuration directories. Select a module to inspect it.
            </p>
            <div className="arch-blocks" role="list">
              {modules
                .filter((m) => m.kind === "source")
                .slice(0, 12)
                .map((m) => (
                  <button
                    type="button"
                    role="listitem"
                    key={m.name}
                    className="arch-block"
                    onClick={() => onSelectModule(m.name)}
                    style={{
                      flexGrow: Math.max(1, Math.round(Math.sqrt(m.lines))),
                    }}
                  >
                    <span className="arch-block-top">
                      <span className="swatch" style={{ background: colorOf(m.mainLanguage) }} aria-hidden="true" />
                      <code>{m.name}</code>
                    </span>
                    <span className="muted small">
                      {m.files} files · {m.lines.toLocaleString()} lines · {m.mainLanguage}
                    </span>
                  </button>
                ))}
            </div>
            <DependencyNotice />
          </div>
        ) : (
          <>
            <header className="arch-head">
              <div>
                <button type="button" className="text-link small" onClick={() => onSelectModule(null)}>
                  ← All modules
                </button>
                <h2>
                  <code>{current.name}</code>
                  <span className={`tag tag-${current.kind}`}>{current.kind}</span>
                </h2>
                <p className="muted">
                  {current.files} files · {current.lines.toLocaleString()} lines · mostly {current.mainLanguage}
                  {current.testFiles > 0 && ` · ${current.testFiles} test files`}
                </p>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() =>
                  onAsk(`What is the responsibility of the ${current.name} module, and how is it organised?`)
                }
              >
                <Icon name="chat" size={14} /> Ask about this module
              </button>
            </header>

            <div className="arch-grid">
              <section className="card">
                <header className="card-head">
                  <h3>Largest files</h3>
                  <span className="card-meta">by lines</span>
                </header>
                <ul className="list">
                  {largest.map((f) => (
                    <li key={f.path}>
                      <button type="button" className="list-row" onClick={() => onOpenFile(f.path)}>
                        <span className="swatch" style={{ background: colorOf(f.language) }} aria-hidden="true" />
                        <code className="path">
                          {f.path.slice(current.name === "(root)" ? 0 : current.name.length + 1)}
                        </code>
                        <span className="list-end num muted">{f.line_count.toLocaleString()}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>

              <section className="card">
                <header className="card-head">
                  <h3>Entry points</h3>
                  <span className="card-meta">by naming convention</span>
                </header>
                {entries.length === 0 ? (
                  <p className="pad muted small">No conventional entry-point files in this module.</p>
                ) : (
                  <ul className="list">
                    {entries.map((e) => (
                      <li key={e.path}>
                        <button type="button" className="list-row" onClick={() => onOpenFile(e.path)}>
                          <Icon name="file" size={13} />
                          <code className="path">{e.path}</code>
                          <span className="list-end muted small">{e.reason}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                <header className="card-head card-head-split">
                  <h3>Tests</h3>
                  <span className="card-meta">{tests.length ? `${tests.length} files by path` : "none by path"}</span>
                </header>
                {tests.length === 0 ? (
                  <p className="pad muted small">
                    No test files inside this module. Tests may live in a separate module.
                  </p>
                ) : (
                  <ul className="list">
                    {tests.slice(0, 6).map((f) => (
                      <li key={f.path}>
                        <button type="button" className="list-row" onClick={() => onOpenFile(f.path)}>
                          <Icon name="check" size={13} />
                          <code className="path">{f.path}</code>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
            <DependencyNotice />
          </>
        )}
      </section>
    </div>
  );
}

function DependencyNotice() {
  return (
    <aside className="notice">
      <Icon name="graph" size={16} />
      <div>
        <strong>Dependencies, layers and coupling hotspots are not shown yet.</strong>
        <p>
          They need the import and call graph from static analysis, which CodeMind is adding next. This view will not
          guess relationships from file names: every edge will come from parsed code, marked verified or inferred.
        </p>
      </div>
    </aside>
  );
}
