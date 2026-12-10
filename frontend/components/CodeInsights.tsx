"use client";

import { useMemo, useState } from "react";
import type { Resource } from "../hooks/useResource";
import type { CodeRoute, GraphSummary } from "../lib/api";
import { FINDING_TITLES, groupFindings, moduleDependencies, packageOf } from "../lib/code";
import { FoldCard } from "./FoldCard";
import { Icon } from "./Icon";
import { ConfidenceChip, NodeBadge } from "./ImpactView";
import { Skeleton } from "./ui";

interface Props {
  graph: Resource<GraphSummary>;
  /** Show only what lies inside this module (a path prefix); null for the whole repository. */
  scope: string | null;
  onOpenFile: (path: string, line?: number) => void;
  onImpact: (key: string, mode?: "impact" | "trace") => void;
}

const inScope = (path: string | null | undefined, scope: string | null) =>
  scope === null || scope === "(root)" ? true : !!path && (path === scope || path.startsWith(`${scope}/`));

/**
 * What static analysis found about the repository's structure: API routes, dependencies between
 * packages and assessments. Every row links to the file and line it comes from.
 */
export function CodeInsights({ graph, scope, onOpenFile, onImpact }: Props) {
  if (graph.status === "idle" || graph.status === "loading") return <Skeleton height={200} />;
  if (graph.status === "error") return <p className="notice-inline">Code analysis is unavailable: {graph.message}</p>;
  const g = graph.value;
  if (g.files_analyzed === 0) {
    return (
      <p className="notice-inline">
        No Python, JavaScript or TypeScript files were analysed in this repository, so there are no routes, dependencies
        or findings to show.
      </p>
    );
  }
  return (
    <div className="insights">
      <p className="muted small insights-meta">
        Static analysis of {g.files_analyzed} of {g.files_total} files: {g.symbols.toLocaleString()} definitions,{" "}
        {Object.values(g.edges)
          .reduce((a, b) => a + b, 0)
          .toLocaleString()}{" "}
        relationships ({g.inferred_edges} inferred).
      </p>
      <div className="insights-grid">
        <RoutesCard
          routes={g.routes.filter((r) => inScope(r.file, scope))}
          onOpenFile={onOpenFile}
          onImpact={onImpact}
        />
        <DependenciesCard imports={g.imports} scope={scope} />
        <FindingsCard summary={g} scope={scope} onOpenFile={onOpenFile} onImpact={onImpact} />
      </div>
    </div>
  );
}

function RoutesCard({
  routes,
  onOpenFile,
  onImpact,
}: {
  routes: CodeRoute[];
  onOpenFile: (path: string, line?: number) => void;
  onImpact: (key: string, mode?: "impact" | "trace") => void;
}) {
  const called = routes.filter((r) => r.callers > 0).length;
  const tested = routes.filter((r) => r.tested).length;
  return (
    <FoldCard
      id="arch.routes"
      title="API routes"
      className="insights-routes"
      meta={routes.length ? <>{`${routes.length} · ${called} called by the frontend · ${tested} tested`}</> : null}
    >
      {routes.length === 0 ? (
        <p className="pad muted small">No HTTP routes are defined here.</p>
      ) : (
        <div className="routes-scroll">
          <table className="routes-table">
            <thead>
              <tr>
                <th scope="col">Method</th>
                <th scope="col">Path</th>
                <th scope="col" className="col-handler">
                  Handler
                </th>
                <th scope="col" className="num">
                  Callers
                </th>
                <th scope="col">Tested</th>
              </tr>
            </thead>
            <tbody>
              {routes.map((r) => (
                <tr key={r.key}>
                  <td>
                    <span className={`method method-${r.method.toLowerCase()}`}>{r.method}</span>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="text-link mono"
                      onClick={() => onImpact(r.key, "trace")}
                      title="Trace what this route runs"
                    >
                      <BreakAfterSlash text={r.path} />
                    </button>
                  </td>
                  <td className="col-handler">
                    {r.handler ? (
                      <button
                        type="button"
                        className="text-link mono muted"
                        onClick={() => onOpenFile(r.file, r.line)}
                        title={`${r.file}:${r.line}`}
                      >
                        {r.handler.name}
                      </button>
                    ) : (
                      <span className="muted small">not found</span>
                    )}
                  </td>
                  <td className="num">
                    {r.callers > 0 ? (
                      <button
                        type="button"
                        className="text-link"
                        onClick={() => onImpact(r.key, "impact")}
                        title="Show the code that requests this route"
                      >
                        {r.callers}
                      </button>
                    ) : (
                      <span className="muted">0</span>
                    )}
                  </td>
                  <td>
                    {r.tested ? <Icon name="check" size={13} className="ok" /> : <span className="muted">–</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </FoldCard>
  );
}

function DependenciesCard({ imports, scope }: { imports: [string, string][]; scope: string | null }) {
  const deps = useMemo(() => {
    const all = moduleDependencies(imports, packageOf);
    return all.filter((d) => inScope(d.from, scope) || inScope(d.to, scope));
  }, [imports, scope]);
  const [all, setAll] = useState(false);
  const shown = all ? deps : deps.slice(0, 12);
  return (
    <FoldCard
      id="arch.deps"
      title="Package dependencies"
      meta={deps.length ? <>{`${deps.length} · by imports`}</> : null}
    >
      {deps.length === 0 ? (
        <p className="pad muted small">No imports between packages{scope ? " in this module" : ""}.</p>
      ) : (
        <>
          <ul className="list deps-list">
            {shown.map((d) => (
              <li key={`${d.from}>${d.to}`} className="dep-row">
                <code className="path">{d.from}</code>
                <Icon name="arrowRight" size={12} />
                <code className="path">{d.to}</code>
                <span className="list-end num muted" title={`${d.imports} file imports`}>
                  {d.imports}
                </span>
              </li>
            ))}
          </ul>
          {deps.length > shown.length || all ? (
            <button type="button" className="text-link small pad-link" onClick={() => setAll(!all)}>
              {all ? "Show fewer" : `Show all ${deps.length}`}
            </button>
          ) : null}
        </>
      )}
    </FoldCard>
  );
}

function FindingsCard({
  summary,
  scope,
  onOpenFile,
  onImpact,
}: {
  summary: GraphSummary;
  scope: string | null;
  onOpenFile: (path: string, line?: number) => void;
  onImpact: (key: string, mode?: "impact" | "trace") => void;
}) {
  const groups = useMemo(
    () => groupFindings(summary.findings.filter((f) => inScope(f.path ?? f.nodes[0]?.path, scope))),
    [summary.findings, scope],
  );
  const total = groups.reduce((n, g) => n + g.items.length, 0);
  return (
    <FoldCard
      id="arch.findings"
      title="Assessments"
      className="insights-findings"
      meta={<>{total === 0 ? "nothing found" : `${total} findings`}</>}
    >
      {total === 0 ? (
        <p className="pad muted small">
          No circular imports, requests to missing routes, untested callers or unused definitions were found.
        </p>
      ) : (
        groups.map((g) => (
          <details key={g.kind} className="finding-group" open={g.items.length <= 8}>
            <summary>
              <Icon name="chevronRight" size={12} className="finding-chevron" />
              <span className="finding-title">{FINDING_TITLES[g.kind].title}</span>
              <span className="count">{g.items.length}</span>
            </summary>
            <p className="finding-help muted small">{FINDING_TITLES[g.kind].help}</p>
            <ul className="list">
              {g.items.map((f, i) => {
                const node = f.nodes[0];
                return (
                  <li key={`${f.kind}|${node?.key ?? f.path}|${i}`} className="impact-item">
                    {node && node.type !== "file" ? (
                      <button
                        type="button"
                        className="list-row impact-row"
                        onClick={() => onImpact(node.key, "impact")}
                        title={f.message}
                      >
                        <NodeBadge node={node} />
                        <span className="node-name">{node.name}</span>
                        <ConfidenceChip confidence={f.confidence} />
                      </button>
                    ) : (
                      <span className="list-row impact-row finding-text" title={f.message}>
                        {f.kind === "cycle" ? f.nodes.map((n) => n.name).join(" → ") : f.message}
                      </span>
                    )}
                    {f.path && (
                      <button
                        type="button"
                        className="evidence-link mono"
                        onClick={() => onOpenFile(f.path!, f.line ?? undefined)}
                      >
                        {f.path.split("/").pop()}
                        {f.line ? `:${f.line}` : ""}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </details>
        ))
      )}
    </FoldCard>
  );
}

/** A URL path that may wrap after each "/" (and nowhere else). */
function BreakAfterSlash({ text }: { text: string }) {
  const parts = text.split("/");
  return (
    <>
      {parts.map((part, i) => (
        <span key={i}>
          {part}
          {i < parts.length - 1 && (
            <>
              /<wbr />
            </>
          )}
        </span>
      ))}
    </>
  );
}
