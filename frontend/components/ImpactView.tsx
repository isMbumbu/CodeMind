"use client";

import { useEffect, useMemo, useState } from "react";
import { useResource } from "../hooks/useResource";
import {
  api,
  type CodeNode,
  type Confidence,
  type Evidence,
  type Impact,
  type ImpactNode,
  type Repository,
  type Trace,
  type TraceNode,
} from "../lib/api";
import { groupByDepth, nodeBadge } from "../lib/code";
import { FoldCard } from "./FoldCard";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

export type ImpactMode = "impact" | "trace";

interface Props {
  repo: Repository;
  /** A node key (sym:..., file:..., route:...) or a plain file path. */
  target: string | null;
  mode: ImpactMode;
  onTarget: (target: string | null, mode?: ImpactMode) => void;
  onOpenFile: (path: string, line?: number) => void;
  onAsk: (question: string) => void;
  /** A name typed elsewhere that matched several definitions (or none exactly): start the search
   * with it so the developer picks. `seq` restarts the search when the same text is sent again. */
  query?: { text: string; seq: number } | null;
  /** False inside Investigate, whose tabs already switch between impact and trace. */
  showModes?: boolean;
}

/** A file path chosen elsewhere in the app becomes a file key here. */
export function toKey(target: string): string {
  return /^(sym|file|route|ext|env):/.test(target) ? target : `file:${target}`;
}

/**
 * Change impact and flow traces from the code graph (static analysis of the indexed commit).
 * Everything listed cites the file and line it comes from and says whether it was resolved by the
 * language's rules (confirmed) or matched by URL or a unique name (inferred). No language model is
 * involved, so nothing here is guessed.
 */
export function ImpactView({ repo, target, mode, onTarget, onOpenFile, onAsk, query, showModes = true }: Props) {
  const key = target ? toKey(target) : null;
  const impact = useResource<Impact>(mode === "impact" && key ? `${repo.id}|i|${key}` : null, () =>
    api.impact(repo.id, key!),
  );
  const trace = useResource<Trace>(mode === "trace" && key ? `${repo.id}|t|${key}` : null, () =>
    api.trace(repo.id, key!),
  );
  const loaded = mode === "impact" ? impact : trace;
  const targetNode =
    mode === "impact"
      ? impact.status === "loaded"
        ? impact.value.target
        : null
      : trace.status === "loaded"
        ? trace.value.root.node
        : null;

  return (
    <div className="view impact">
      <header className="impact-head">
        <div className="impact-title">
          <h2>{mode === "impact" ? "Change impact" : "Flow trace"}</h2>
          {showModes && (
          <div className="seg" role="tablist" aria-label="Analysis">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "impact"}
              className={mode === "impact" ? "active" : ""}
              onClick={() => onTarget(target, "impact")}
            >
              What does a change affect?
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "trace"}
              className={mode === "trace" ? "active" : ""}
              onClick={() => onTarget(target, "trace")}
            >
              What does it run?
            </button>
          </div>
          )}
        </div>
        <p className="muted">
          {mode === "impact"
            ? "Pick a function, class or file you plan to change: see what depends on it, which API routes and screens reach it, and which tests cover it."
            : "Pick a function, component or API route: follow what it calls, across the frontend and backend, down to models, services and settings."}
        </p>
        <NodePicker
          key={query?.seq ?? 0}
          repoId={repo.id}
          initialQuery={query?.text ?? ""}
          onPick={(n) => onTarget(n.key, mode)}
        />
      </header>

      {!key && <ImpactIntro mode={mode} />}

      {key && loaded.status === "loading" && (
        <div className="impact-body">
          <Skeleton height={90} />
          <Skeleton height={220} />
        </div>
      )}
      {key && loaded.status === "error" && <p className="notice-inline">{loaded.message}</p>}

      {targetNode && (
        <TargetCard
          node={targetNode}
          mode={mode}
          onOpenFile={onOpenFile}
          onSwitch={() => onTarget(key, mode === "impact" ? "trace" : "impact")}
          onAsk={() =>
            onAsk(
              mode === "impact"
                ? `I plan to change ${targetNode.name}${targetNode.path ? ` in ${targetNode.path}` : ""}. What could break, and what should I test?`
                : `Walk me through what happens when ${targetNode.name} runs.`,
            )
          }
        />
      )}
      {mode === "impact" && impact.status === "loaded" && (
        <ImpactResult impact={impact.value} onOpenFile={onOpenFile} onTarget={(k) => onTarget(k, "impact")} />
      )}
      {mode === "trace" && trace.status === "loaded" && (
        <TraceResult trace={trace.value} onOpenFile={onOpenFile} onTarget={(k) => onTarget(k, "trace")} />
      )}

      {loaded.status === "loaded" && (
        <p className="impact-foot muted small">
          From static analysis of commit <code>{(repo.commit_sha ?? "").slice(0, 7)}</code>.{" "}
          <ConfidenceChip confidence="confirmed" /> resolved through imports and calls.{" "}
          <ConfidenceChip confidence="inferred" /> matched by URL or by a unique method name. Code used dynamically or
          by a framework is not visible to static analysis.
        </p>
      )}
    </div>
  );
}

function ImpactIntro({ mode }: { mode: ImpactMode }) {
  return (
    <section className="card impact-intro">
      <ul>
        {mode === "impact" ? (
          <>
            <li>
              <b>Depends on this</b>: callers, importers and subclasses, up to three steps away.
            </li>
            <li>
              <b>Reached through</b>: API routes whose handler is affected, and frontend code that requests them.
            </li>
            <li>
              <b>Tests</b>: tests that call it, call something that uses it, or request an affected route, and the
              callers that no test reaches.
            </li>
          </>
        ) : (
          <>
            <li>
              <b>Calls and renders</b>, followed through nested functions and components.
            </li>
            <li>
              <b>Frontend to backend</b>: requests are matched to the routes that serve them, then to their handlers.
            </li>
            <li>
              <b>Edges of the system</b>: database models, external services and environment variables.
            </li>
          </>
        )}
      </ul>
    </section>
  );
}

function NodePicker({
  repoId,
  initialQuery,
  onPick,
}: {
  repoId: string;
  initialQuery: string;
  onPick: (node: CodeNode) => void;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [debounced, setDebounced] = useState(initialQuery.trim());
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 160);
    return () => clearTimeout(t);
  }, [query]);
  const results = useResource<CodeNode[]>(debounced ? `${repoId}|q|${debounced}` : null, () =>
    api.searchCode(repoId, debounced),
  );
  return (
    <div className="impact-search-wrap">
      <div className="impact-search">
        <Icon name="search" size={15} />
        <input
          type="search"
          placeholder="Search functions, classes, components or files…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search the code graph"
        />
      </div>
      {query.trim() && results.status === "loaded" && (
        <ul className="impact-results" role="listbox" aria-label="Matching definitions and files">
          {results.value.length === 0 && <li className="pad muted small">No definition or file matches.</li>}
          {results.value.map((n) => (
            <li key={n.key}>
              <button
                type="button"
                role="option"
                aria-selected={false}
                className="list-row"
                onClick={() => {
                  onPick(n);
                  setQuery("");
                }}
              >
                <NodeBadge node={n} />
                <span className="node-name">{n.name}</span>
                <code className="path list-end muted">
                  {n.path}
                  {n.line ? `:${n.line}` : ""}
                </code>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TargetCard({
  node,
  mode,
  onOpenFile,
  onSwitch,
  onAsk,
}: {
  node: CodeNode;
  mode: ImpactMode;
  onOpenFile: (path: string, line?: number) => void;
  onSwitch: () => void;
  onAsk: () => void;
}) {
  return (
    <section className="card impact-target" aria-label="Target">
      <div className="impact-target-main">
        <NodeBadge node={node} />
        <div className="impact-target-text">
          <h3>{node.name}</h3>
          {node.path && (
            <button
              type="button"
              className="text-link small mono"
              onClick={() => onOpenFile(node.path!, node.line ?? undefined)}
            >
              {node.path}
              {node.line
                ? `:${node.line}${node.end_line && node.end_line !== node.line ? `–${node.end_line}` : ""}`
                : ""}
            </button>
          )}
          {node.signature && <code className="impact-signature">{node.signature}</code>}
        </div>
      </div>
      <div className="impact-target-actions">
        <button type="button" className="btn" onClick={onSwitch}>
          <Icon name={mode === "impact" ? "graph" : "impact"} size={14} />
          {mode === "impact" ? "Trace what it runs" : "See what depends on it"}
        </button>
        <button type="button" className="btn" onClick={onAsk}>
          <Icon name="chat" size={14} /> Ask CodeMind
        </button>
      </div>
    </section>
  );
}

function ImpactResult({
  impact,
  onOpenFile,
  onTarget,
}: {
  impact: Impact;
  onOpenFile: (path: string, line?: number) => void;
  onTarget: (key: string) => void;
}) {
  const groups = useMemo(() => groupByDepth(impact.dependents), [impact.dependents]);
  const direct = impact.dependents.filter((d) => d.depth === 1).length;
  const directTests = impact.tests.filter((t) => t.direct).length;
  const testFiles = new Set(impact.tests.map((t) => t.test_file)).size;
  return (
    <div className="impact-body">
      <section className="impact-stats" aria-label="Summary">
        <Stat label="Direct dependents" value={direct} />
        <Stat label="Further dependents" value={impact.dependents.length - direct} />
        <Stat label="API routes" value={impact.routes.length} />
        <Stat label="Frontend callers" value={impact.frontend_callers.length} />
        <Stat label="Test files" value={testFiles} hint={directTests ? `${directTests} call it directly` : undefined} />
        <Stat
          label="Untested callers"
          value={impact.untested_dependents.length}
          tone={impact.untested_dependents.length ? "warn" : undefined}
        />
      </section>
      {impact.truncated && (
        <p className="notice-inline">The list was cut at 200 dependents; the target is used very widely.</p>
      )}

      <div className="impact-cols">
        <div className="impact-col">
          <FoldCard id="impact.dependents" title="Depends on this" meta={<>callers, importers, subclasses</>}>
            {impact.dependents.length === 0 ? (
              <p className="pad muted small">
                Nothing in the repository calls, imports or extends it
                {impact.contains ? " or anything it contains" : ""}. It may be an entry point, or used by a framework.
              </p>
            ) : (
              groups.map((g) => (
                <div key={g.depth} className="impact-group">
                  <h4>
                    {g.label} <span className="count">{g.items.length}</span>
                  </h4>
                  <ul className="list">
                    {g.items.map((d) => (
                      <ImpactRow key={d.node.key} item={d} onOpenFile={onOpenFile} onTarget={onTarget} />
                    ))}
                  </ul>
                </div>
              ))
            )}
          </FoldCard>
        </div>
        <div className="impact-col">
          <FoldCard id="impact.reach" title="Reached through" meta={<>API routes and the code that calls them</>}>
            {impact.routes.length === 0 ? (
              <p className="pad muted small">No API route&apos;s handler depends on it.</p>
            ) : (
              <ul className="list">
                {impact.routes.map((r) => (
                  <ImpactRow key={r.node.key} item={r} onOpenFile={onOpenFile} onTarget={onTarget} />
                ))}
              </ul>
            )}
            {impact.frontend_callers.length > 0 && (
              <>
                <h4 className="impact-sub">Frontend code requesting those routes</h4>
                <ul className="list">
                  {impact.frontend_callers.map((c) => (
                    <ImpactRow key={c.node.key} item={c} onOpenFile={onOpenFile} onTarget={onTarget} />
                  ))}
                </ul>
              </>
            )}
          </FoldCard>

          <FoldCard id="impact.tests" title="Tests" meta={<>that reach it</>}>
            {impact.tests.length === 0 ? (
              <p className="pad muted small">
                No test calls it, calls something that depends on it, or requests an affected route.
              </p>
            ) : (
              <ul className="list">
                {impact.tests.map((t) => (
                  <li key={`${t.test_file}|${t.covers.key}`}>
                    <button
                      type="button"
                      className="list-row impact-row"
                      onClick={() => onOpenFile(t.evidence.path, t.evidence.line)}
                      title={`${t.evidence.path}:${t.evidence.line}`}
                    >
                      <Icon name="check" size={13} />
                      <code className="path">{t.test_file}</code>
                      <span className="impact-row-meta muted small">
                        {t.direct ? "calls it" : `via ${t.covers.name}`}
                      </span>
                      <ConfidenceChip confidence={t.confidence} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {impact.untested_dependents.length > 0 && (
              <>
                <h4 className="impact-sub impact-warn">
                  <Icon name="alert" size={13} /> Direct callers no test reaches
                </h4>
                <ul className="list">
                  {impact.untested_dependents.map((n) => (
                    <li key={n.key}>
                      <button type="button" className="list-row impact-row" onClick={() => onTarget(n.key)}>
                        <NodeBadge node={n} />
                        <span className="node-name">{n.name}</span>
                        <code className="path list-end muted">{n.path}</code>
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </FoldCard>

          {(impact.side_effects.length > 0 || impact.entry_points.length > 0) && (
            <FoldCard id="impact.edges" title="Touches" meta={<>settings, services, entry points</>}>
              <ul className="list">
                {impact.side_effects.map((s) => (
                  <li key={s.node.key}>
                    <button
                      type="button"
                      className="list-row impact-row"
                      onClick={() => onOpenFile(s.evidence.path, s.evidence.line)}
                    >
                      <NodeBadge node={s.node} />
                      <span className="node-name">{s.node.name}</span>
                      <code className="path list-end muted">
                        {s.evidence.path.split("/").pop()}:{s.evidence.line}
                      </code>
                    </button>
                  </li>
                ))}
                {impact.entry_points.map((p) => (
                  <li key={p}>
                    <button type="button" className="list-row impact-row" onClick={() => onOpenFile(p)}>
                      <span className="node-badge">entry</span>
                      <code className="path">{p}</code>
                    </button>
                  </li>
                ))}
              </ul>
            </FoldCard>
          )}
        </div>
      </div>
    </div>
  );
}

function ImpactRow({
  item,
  onOpenFile,
  onTarget,
}: {
  item: ImpactNode;
  onOpenFile: (path: string, line?: number) => void;
  onTarget: (key: string) => void;
}) {
  const { node, evidence } = item;
  return (
    <li className="impact-item">
      <button
        type="button"
        className="list-row impact-row"
        onClick={() => onTarget(node.key)}
        title={`Show what depends on ${node.name}`}
      >
        <NodeBadge node={node} />
        <span className="node-name">{node.name}</span>
        <ConfidenceChip confidence={item.confidence} />
      </button>
      <EvidenceLink evidence={evidence} onOpenFile={onOpenFile} />
    </li>
  );
}

export const EVIDENCE_VERB: Record<string, string> = {
  calls: "calls",
  references: "uses",
  renders: "renders",
  inherits: "extends",
  uses_model: "uses model",
  imports: "imports",
  handles: "handled at",
  http_request: "requests",
  external_call: "calls service",
  reads_env: "reads",
  contains: "defined",
  route: "defined at",
};

function EvidenceLink({
  evidence,
  onOpenFile,
}: {
  evidence: Evidence;
  onOpenFile: (path: string, line?: number) => void;
}) {
  return (
    <button
      type="button"
      className="evidence-link mono"
      onClick={() => onOpenFile(evidence.path, evidence.line)}
      title={`${evidence.detail ? `${evidence.detail} · ` : ""}${evidence.path}:${evidence.line}`}
    >
      {EVIDENCE_VERB[evidence.kind] ?? evidence.kind} · {evidence.path.split("/").pop()}:{evidence.line}
    </button>
  );
}

function TraceResult({
  trace,
  onOpenFile,
  onTarget,
}: {
  trace: Trace;
  onOpenFile: (path: string, line?: number) => void;
  onTarget: (key: string) => void;
}) {
  const count = useMemo(() => {
    let n = 0;
    const walk = (t: TraceNode) => {
      n += 1;
      t.children.forEach(walk);
    };
    walk(trace.root);
    return n - 1;
  }, [trace.root]);
  return (
    <div className="impact-body">
      <FoldCard id="trace.tree" title="What runs" meta={<>{count} steps · in source order</>}>
        {trace.root.children.length === 0 ? (
          <p className="pad muted small">
            It calls nothing defined in this repository (only libraries, or code the analysis cannot resolve).
          </p>
        ) : (
          <ul className="trace-tree" role="tree" aria-label="What runs">
            {trace.root.children.map((c) => (
              <TraceBranch
                key={`${c.node.key}|${c.evidence?.line}`}
                node={c}
                onOpenFile={onOpenFile}
                onTarget={onTarget}
              />
            ))}
          </ul>
        )}
        {trace.truncated && (
          <p className="pad muted small">The trace was cut short; pick a deeper step to continue from there.</p>
        )}
      </FoldCard>
    </div>
  );
}

function TraceBranch({
  node,
  onOpenFile,
  onTarget,
}: {
  node: TraceNode;
  onOpenFile: (path: string, line?: number) => void;
  onTarget: (key: string) => void;
}) {
  const [open, setOpen] = useState(true);
  const hasChildren = node.children.length > 0;
  const traceable = node.node.type !== "env" && node.node.type !== "external";
  return (
    <li role="treeitem" aria-selected={false} aria-expanded={hasChildren ? open : undefined} className="trace-item">
      <div className="trace-row">
        {hasChildren ? (
          <button
            type="button"
            className="trace-toggle"
            aria-label={open ? `Collapse ${node.node.name}` : `Expand ${node.node.name}`}
            onClick={() => setOpen(!open)}
          >
            <Icon name="chevronRight" size={12} className={open ? "is-open" : ""} />
          </button>
        ) : (
          <span className="trace-toggle" aria-hidden="true" />
        )}
        <NodeBadge node={node.node} />
        {traceable ? (
          <button
            type="button"
            className="node-name trace-name"
            onClick={() => onTarget(node.node.key)}
            title="Trace from here"
          >
            {node.node.name}
          </button>
        ) : (
          <span className="node-name">{node.node.name}</span>
        )}
        {node.repeated && <span className="muted small">shown above</span>}
        <ConfidenceChip confidence={node.confidence} />
        {node.evidence && <EvidenceLink evidence={node.evidence} onOpenFile={onOpenFile} />}
      </div>
      {hasChildren && open && (
        <ul role="group">
          {node.children.map((c) => (
            <TraceBranch
              key={`${c.node.key}|${c.evidence?.line}`}
              node={c}
              onOpenFile={onOpenFile}
              onTarget={onTarget}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export function NodeBadge({ node }: { node: CodeNode }) {
  return <span className={`node-badge node-${node.type} kind-${node.kind ?? "none"}`}>{nodeBadge(node)}</span>;
}

export function ConfidenceChip({ confidence }: { confidence: Confidence }) {
  return (
    <span
      className={`conf conf-${confidence}`}
      title={
        confidence === "confirmed"
          ? "Confirmed: resolved through the language's imports and calls"
          : "Inferred: matched by URL or by a unique method name; check it"
      }
    >
      {confidence}
    </span>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: number; hint?: string; tone?: "warn" }) {
  return (
    <div className={`impact-stat ${tone === "warn" ? "is-warn" : ""}`}>
      <span className="impact-stat-value num">{value}</span>
      <span className="impact-stat-label">{label}</span>
      {hint && <span className="impact-stat-hint muted small">{hint}</span>}
    </div>
  );
}
