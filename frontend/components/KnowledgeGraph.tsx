"use client";

import { useMemo, useState } from "react";
import type { Resource } from "../hooks/useResource";
import { moduleOf } from "../lib/analysis";
import type { GraphSummary } from "../lib/api";
import { buildPreview, colorOfGroup, OTHER_COLOR } from "../lib/graphLayout";
import { Icon, type IconName } from "./Icon";
import { Skeleton } from "./ui";

const WIDTH = 560;
const HEIGHT = 250;

export type GraphAction = "impact" | "trace" | "changes" | "architecture";

const ACTIONS: { action: GraphAction; label: string; icon: IconName }[] = [
  { action: "trace", label: "Trace a flow", icon: "graph" },
  { action: "impact", label: "Change impact", icon: "impact" },
  { action: "changes", label: "Review a pull request", icon: "shield" },
];

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/**
 * The code graph at a glance: the most connected files and the imports between them (static
 * analysis of the indexed commit, nothing inferred by a model). A dot opens that file's change
 * impact; the actions start an investigation.
 */
export function KnowledgeGraph({
  graph,
  onOpenImpact,
  onAction,
}: {
  graph: Resource<GraphSummary>;
  onOpenImpact: (path: string) => void;
  onAction: (action: GraphAction) => void;
}) {
  const summary = graph.status === "loaded" ? graph.value : null;
  const preview = useMemo(
    () => (summary ? buildPreview(summary.imports, moduleOf, { width: WIDTH, height: HEIGHT }) : null),
    [summary],
  );
  const [hover, setHover] = useState<number | null>(null);
  const topKinds = summary ? Object.entries(summary.symbol_kinds ?? {}).slice(0, 3) : [];
  const neighbours = useMemo(() => {
    if (hover === null || !preview) return new Set<number>();
    const near = new Set<number>([hover]);
    for (const [a, b] of preview.edges) {
      if (a === hover) near.add(b);
      if (b === hover) near.add(a);
    }
    return near;
  }, [hover, preview]);
  const hovered = hover !== null && preview ? preview.nodes[hover] : null;

  return (
    <section className="card kg" aria-labelledby="kg-title">
      <header className="kg-head">
        <h3 id="kg-title" className="kg-title">
          Knowledge graph
        </h3>
        <div className="kg-chips">
          {topKinds.map(([kind, count]) => (
            <span key={kind} className="kg-chip">
              <b>{count.toLocaleString()}</b> {kind}
            </span>
          ))}
        </div>
        <button type="button" className="btn btn-quiet kg-open" onClick={() => onAction("architecture")}>
          <Icon name="graph" size={13} /> Open architecture
        </button>
      </header>

      {graph.status === "error" && (
        <p className="pad muted small">No code graph for this snapshot yet: it is built after indexing.</p>
      )}
      {(graph.status === "loading" || graph.status === "idle") && (
        <div className="pad">
          <Skeleton height={HEIGHT} />
        </div>
      )}
      {preview && preview.nodes.length === 0 && (
        <p className="pad muted small">
          No imports between analysed files (Python, JavaScript and TypeScript are analysed).
        </p>
      )}
      {preview && summary && preview.nodes.length > 0 && (
        <>
          <div className="kg-canvas">
            <svg
              viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
              role="img"
              aria-label={`Import graph: the ${preview.nodes.length} most connected of ${preview.connectedFiles} files, ${preview.edges.length} of ${preview.totalEdges} import links`}
              onMouseLeave={() => setHover(null)}
            >
              <g className="kg-edges">
                {preview.edges.map(([a, b], i) => {
                  const lit = hover !== null && neighbours.has(a) && neighbours.has(b) && (a === hover || b === hover);
                  return (
                    <line
                      key={i}
                      x1={preview.nodes[a].x}
                      y1={preview.nodes[a].y}
                      x2={preview.nodes[b].x}
                      y2={preview.nodes[b].y}
                      className={lit ? "lit" : hover !== null ? "dim" : undefined}
                    />
                  );
                })}
              </g>
              <g>
                {preview.nodes.map((node, i) => (
                  <g
                    key={node.id}
                    className={`kg-node ${hover !== null && !neighbours.has(i) ? "dim" : ""}`}
                    onMouseEnter={() => setHover(i)}
                    onFocus={() => setHover(i)}
                    onBlur={() => setHover(null)}
                    onClick={() => onOpenImpact(node.id)}
                    onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onOpenImpact(node.id)}
                    tabIndex={0}
                    role="button"
                    aria-label={`${node.id}: ${plural(node.degree, "import link")}. Open its change impact.`}
                  >
                    <circle cx={node.x} cy={node.y} r={node.r + 6} className="kg-hit" />
                    <circle
                      cx={node.x}
                      cy={node.y}
                      r={node.r}
                      fill={colorOfGroup(preview.groups, node.group)}
                      className="kg-dot"
                    />
                  </g>
                ))}
              </g>
            </svg>
            {hovered && (
              <div
                className="kg-tip"
                style={{
                  left: `${(hovered.x / WIDTH) * 100}%`,
                  top: `${(hovered.y / HEIGHT) * 100}%`,
                }}
                role="status"
              >
                <code>{hovered.id}</code>
                <span>
                  {hovered.group} · {plural(hovered.degree, "import link")}
                </span>
                <span className="muted">Click for change impact</span>
              </div>
            )}
          </div>
          <footer className="kg-foot">
            <ul className="kg-legend" aria-label="Modules">
              {preview.groups.map((group) => (
                <li key={group}>
                  <span
                    className="swatch round"
                    style={{ background: colorOfGroup(preview.groups, group) }}
                    aria-hidden="true"
                  />
                  {group}
                </li>
              ))}
              {preview.nodes.some((n) => !preview.groups.includes(n.group)) && (
                <li>
                  <span className="swatch round" style={{ background: OTHER_COLOR }} aria-hidden="true" />
                  other
                </li>
              )}
            </ul>
            <span className="muted small">
              {preview.nodes.length < preview.connectedFiles
                ? `${preview.nodes.length} most connected of ${preview.connectedFiles} files`
                : plural(preview.nodes.length, "file")}{" "}
              · {plural(preview.totalEdges, "import link")} · size is links
            </span>
          </footer>
        </>
      )}
      <div className="kg-actions">
        {ACTIONS.map((a) => (
          <button key={a.action} type="button" className="btn" onClick={() => onAction(a.action)}>
            <Icon name={a.icon} size={14} /> {a.label}
          </button>
        ))}
      </div>
    </section>
  );
}

/** Definitions by kind as ranked bars on one baseline (one hue: magnitude, not identity). */
export function SymbolKinds({ graph }: { graph: Resource<GraphSummary> }) {
  const summary = graph.status === "loaded" ? graph.value : null;
  const kinds = summary ? Object.entries(summary.symbol_kinds ?? {}) : [];
  const max = Math.max(1, ...kinds.map(([, n]) => n));
  return (
    <section className="card sk" aria-labelledby="sk-title">
      <header className="sk-head">
        <h3 id="sk-title" className="kg-title">
          Definitions by kind
        </h3>
        {summary && (
          <span className="muted small num">
            {summary.symbols.toLocaleString()} total · {summary.files_analyzed.toLocaleString()} of{" "}
            {summary.files_total.toLocaleString()} files analysed
          </span>
        )}
      </header>
      {!summary && graph.status !== "error" && (
        <div className="pad">
          <Skeleton height={120} />
        </div>
      )}
      {graph.status === "error" && <p className="pad muted small">Available once the code graph is built.</p>}
      {summary && !summary.symbol_kinds && (
        <p className="pad muted small">This server does not report definitions by kind yet.</p>
      )}
      {summary?.symbol_kinds && kinds.length === 0 && (
        <p className="pad muted small">No definitions found in analysed files.</p>
      )}
      {kinds.length > 0 && (
        <ul className="sk-list">
          {kinds.map(([kind, count]) => {
            const share = summary && summary.symbols ? count / summary.symbols : 0;
            return (
              <li key={kind} title={`${plural(count, kind)} · ${(share * 100).toFixed(1)}% of definitions`}>
                <span className="sk-name">{kind}</span>
                <span className="sk-track" aria-hidden="true">
                  <span className="sk-bar" style={{ width: `${(count / max) * 100}%` }} />
                </span>
                <span className="num sk-count">{count.toLocaleString()}</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
