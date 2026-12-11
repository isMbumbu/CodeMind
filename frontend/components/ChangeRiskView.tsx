"use client";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  ApiError,
  type ChangedSymbol,
  type ChangeReport,
  type ChangeReview,
  type ImpactNode,
  type Repository,
} from "../lib/api";
import {
  blobUrl,
  changedPaths,
  codeSpans,
  freshnessText,
  parseChangeInput,
  RISK_LABEL,
  symbolsByFile,
} from "../lib/changes";
import { groupByDepth } from "../lib/code";
import { FoldCard } from "./FoldCard";
import { Icon } from "./Icon";
import { ConfidenceChip, EVIDENCE_VERB, NodeBadge, Stat } from "./ImpactView";
import { CopyButton, Skeleton } from "./ui";

interface Props {
  repo: Repository;
  onOpenFile: (path: string, line?: number) => void;
  /** A pull request or range sent from an investigation: analysed on arrival. `seq` reruns it. */
  request?: { input: string; seq: number } | null;
}

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "loaded"; report: ChangeReport };

// The last analysis per repository, kept while the page is open so switching views does not lose it.
const lastRun = new Map<string, { input: string; report: ChangeReport }>();

let handledRequest = 0;

export function ChangeRiskView({ repo, onOpenFile, request }: Props) {
  const [input, setInput] = useState(() => lastRun.get(repo.id)?.input ?? "");
  const [state, setState] = useState<State>(() => {
    const saved = lastRun.get(repo.id);
    return saved ? { status: "loaded", report: saved.report } : { status: "idle" };
  });
  const current = useRef(0);

  useEffect(() => {
    const saved = lastRun.get(repo.id);
    setInput(saved?.input ?? "");
    setState(saved ? { status: "loaded", report: saved.report } : { status: "idle" });
    current.current += 1; // a request still running for another repository is ignored
  }, [repo.id]);

  const analyse = async (input: string) => {
    const target = parseChangeInput(input, repo.full_name);
    if ("error" in target) {
      setState({ status: "error", message: target.error });
      return;
    }
    const id = ++current.current;
    setState({ status: "loading" });
    try {
      const report = await api.analyzeChange(repo.id, target);
      if (id !== current.current) return;
      lastRun.set(repo.id, { input, report });
      setState({ status: "loaded", report });
    } catch (err) {
      if (id !== current.current) return;
      const message = err instanceof ApiError || err instanceof Error ? err.message : "The analysis failed.";
      setState({ status: "error", message });
    }
  };

  const run = (event: FormEvent) => {
    event.preventDefault();
    void analyse(input);
  };

  // Sent from an investigation: show what is being analysed and run it.
  const analyseRef = useRef(analyse);
  analyseRef.current = analyse;
  useEffect(() => {
    // Each request runs once, not again every time the view is opened.
    if (!request || request.seq <= handledRequest) return;
    handledRequest = request.seq;
    setInput(request.input);
    void analyseRef.current(request.input);
  }, [request]);

  return (
    <div className="view impact changes">
      <header className="impact-head">
        <div className="impact-title">
          <h2>Change risk</h2>
        </div>
        <p className="muted">
          Analyse a pull request before it merges: which definitions it changes, what depends on them, which API routes
          and screens reach them, which tests cover them, and what may break.
        </p>
        <form className="change-form" onSubmit={(e) => void run(e)}>
          <div className="impact-search">
            <Icon name="search" size={15} />
            <input
              aria-label="Pull request or commits to compare"
              placeholder={`Pull request number or link, or base...head (e.g. 42 or main...feature)`}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              spellCheck={false}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={state.status === "loading"}>
            {state.status === "loading" ? "Analysing…" : "Analyse"}
          </button>
        </form>
      </header>

      {state.status === "idle" && <ChangeIntro repo={repo} />}
      {state.status === "loading" && (
        <div className="impact-body" aria-busy="true">
          <p className="muted small">
            Reading the change from GitHub and analysing both versions of every changed file. Large pull requests take
            up to a minute.
          </p>
          <Skeleton height={90} />
          <Skeleton height={220} />
        </div>
      )}
      {state.status === "error" && (
        <p className="notice-inline" role="alert">
          {state.message}
        </p>
      )}
      {state.status === "loaded" && <Report report={state.report} repo={repo} onOpenFile={onOpenFile} />}
    </div>
  );
}

function ChangeIntro({ repo }: { repo: Repository }) {
  return (
    <section className="card impact-intro">
      <p>For a pull request of {repo.full_name}, or any two commits, branches or tags, CodeMind reports:</p>
      <ul>
        <li>the functions, classes and components it adds, changes or removes;</li>
        <li>what depends on them, up to three steps away, and which API routes and frontend code reach them;</li>
        <li>which tests reach the changed code, and which changed code no test reaches;</li>
        <li>
          risks with the lines they rest on: removed code still in use, changed signatures with callers left as they
          were, requests to routes that no longer exist, migrations and new settings.
        </li>
      </ul>
      <p className="muted small">
        Everything comes from static analysis, not a language model. Copy the report as Markdown to paste into the pull
        request.
      </p>
    </section>
  );
}

function Rich({ text }: { text: string }) {
  return <>{codeSpans(text).map((s, i) => (s.code ? <code key={i}>{s.text}</code> : <span key={i}>{s.text}</span>))}</>;
}

interface CiteProps {
  report: ChangeReport;
  repo: Repository;
  changed: Set<string>;
  path: string;
  line: number | null;
  kind?: string;
  base?: boolean;
  onOpenFile: (path: string, line?: number) => void;
}

/** A cited line: changed files open on GitHub at the change's commit, the rest in the code view. */
function Cite({ report, repo, changed, path, line, kind, base, onOpenFile }: CiteProps) {
  const where = `${path.split("/").pop()}${line ? `:${line}` : ""}`;
  const label = kind ? `${EVIDENCE_VERB[kind] ?? kind} · ${where}` : where;
  if (changed.has(path)) {
    return (
      <a
        className="evidence-link mono"
        href={blobUrl(report, repo.source_url, path, line, base)}
        target="_blank"
        rel="noreferrer"
        title={`${path}${line ? `:${line}` : ""} in this change (opens GitHub)`}
      >
        {label} <Icon name="external" size={11} />
      </a>
    );
  }
  return (
    <button
      type="button"
      className="evidence-link mono"
      onClick={() => onOpenFile(path, line ?? undefined)}
      title={`${path}${line ? `:${line}` : ""}`}
    >
      {label}
    </button>
  );
}

function Report({
  report,
  repo,
  onOpenFile,
}: {
  report: ChangeReport;
  repo: Repository;
  onOpenFile: (path: string, line?: number) => void;
}) {
  const changed = useMemo(() => changedPaths(report), [report]);
  const files = useMemo(() => symbolsByFile(report.symbols), [report.symbols]);
  const [showShell, setShowShell] = useState(false);
  const shell = useMemo(() => new Set(report.review?.app_shell ?? []), [report.review]);
  const shown = useMemo(
    () => (showShell ? report.dependents : report.dependents.filter((n) => !shell.has(n.node.key))),
    [report.dependents, shell, showShell],
  );
  const depthGroups = useMemo(() => groupByDepth(shown), [shown]);
  const untested = useMemo(() => new Set(report.untested), [report.untested]);
  const code = report.symbols.filter((s) => !s.node.test);
  const cite = { report, repo, changed, onOpenFile };
  const subject = report.number ? `#${report.number} ${report.title ?? ""}` : "Commit range";

  return (
    <div className="impact-body">
      <section className="card impact-target change-summary" aria-label="Change">
        <div className="impact-target-main">
          <span className={`risk-badge risk-${report.level ?? "none"}`}>
            {report.level ? RISK_LABEL[report.level] : "No risk rule matched"}
          </span>
          <div className="impact-target-text">
            <h3>{subject}</h3>
            <span className="muted small mono">
              {report.base_sha.slice(0, 7)} → {report.head_sha.slice(0, 7)} · {report.files.length} files · +
              {report.additions} −{report.deletions}
            </span>
          </div>
        </div>
        <div className="impact-target-actions">
          <span className="copy-markdown">
            <CopyButton text={report.markdown} label="Copy report as Markdown" />
            <span className="small">Markdown</span>
          </span>
          <a className="btn" href={report.url} target="_blank" rel="noreferrer">
            <Icon name="github" size={14} /> Open on GitHub
          </a>
        </div>
      </section>

      {report.review && report.files.length > 0 && <ReviewSummary review={report.review} cite={cite} />}

      {report.notes.map((n) => (
        <p key={n} className="notice-inline small">
          {n}
        </p>
      ))}

      {report.files.length === 0 ? (
        <p className="card pad muted">There are no changes between these commits.</p>
      ) : (
        <>
          <section className="impact-stats" aria-label="Summary">
            <Stat label="Changed definitions" value={code.length} />
            <Stat label="Dependents" value={report.dependents.length} hint="up to three steps away" />
            <Stat label="API routes" value={report.routes.length} />
            <Stat label="Frontend callers" value={report.frontend_callers.length} />
            <Stat label="Test files changed" value={report.tests_changed.length} />
            {report.review?.test_files === 0 ? (
              <Stat label="Tests in repository" value={0} hint="nothing is checked automatically" tone="warn" />
            ) : (
              <Stat label="Untested changes" value={untested.size} tone={untested.size ? "warn" : undefined} />
            )}
          </section>

          <div className="impact-cols">
            <div className="impact-col">
              <FoldCard id="changes.risks" title="Risks" meta={<>rules over the graph, with their evidence</>}>
                {report.risks.length === 0 ? (
                  <p className="pad muted small">
                    No risk rule matched. Static analysis cannot see dynamic calls, dependency injection or framework
                    registration, so review the change as usual.
                  </p>
                ) : (
                  <ul className="list risk-list">
                    {report.risks.map((r, i) => (
                      <li key={`${r.kind}-${i}`} className={`risk-item risk-${r.level}`}>
                        <span className={`risk-level risk-${r.level}`}>{r.level}</span>
                        <div className="risk-text">
                          <p>
                            <Rich text={r.message} />
                          </p>
                          {r.evidence.length > 0 && (
                            <div className="risk-cites">
                              {r.evidence.slice(0, 6).map((e, j) => (
                                <Cite key={j} {...cite} path={e.path} line={e.line} kind={e.kind} />
                              ))}
                              {r.evidence.length > 6 && (
                                <span className="muted small">and {r.evidence.length - 6} more</span>
                              )}
                            </div>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </FoldCard>

              <FoldCard
                id="changes.definitions"
                title="Changed definitions"
                meta={
                  <>
                    {report.symbols.length} in {files.length} files
                  </>
                }
              >
                {files.length === 0 ? (
                  <p className="pad muted small">
                    No functions, classes or components changed: the change is to documentation, data or configuration,
                    or to code outside any definition.
                  </p>
                ) : (
                  files.map((g) => (
                    <div key={g.path} className="impact-group">
                      <h4 className="mono">{g.path}</h4>
                      <ul className="list">
                        {g.symbols.map((s) => (
                          <SymbolRow
                            key={`${s.change}|${s.node.key}`}
                            symbol={s}
                            untested={untested.has(s.node.key)}
                            cite={cite}
                          />
                        ))}
                      </ul>
                    </div>
                  ))
                )}
              </FoldCard>
            </div>

            <div className="impact-col">
              <FoldCard id="changes.routes" title="API routes" meta={<>added, removed or reaching changed code</>}>
                {report.routes.length === 0 ? (
                  <p className="pad muted small">No API route is added, removed or reaches the changed code.</p>
                ) : (
                  <ul className="list">
                    {report.routes.map((r) => (
                      <li key={r.key} className="impact-item">
                        <div className="list-row impact-row">
                          <span className="node-badge node-route">API</span>
                          <span className="node-name">
                            {r.method} {r.path}
                          </span>
                          <span className={`change-chip change-${r.change}`}>{ROUTE_CHANGE[r.change]}</span>
                        </div>
                        <Cite {...cite} path={r.file} line={r.line} base={r.change === "removed"} />
                        {r.callers.length > 0 && (
                          <p className="impact-warn small">
                            Still requested by {r.callers.map((c) => c.node.name).join(", ")}
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </FoldCard>

              {report.frontend_callers.length > 0 && (
                <FoldCard id="changes.frontend" title="Frontend callers" meta={<>request routes reaching the change</>}>
                  <ul className="list">
                    {report.frontend_callers.map((n) => (
                      <NodeRow key={n.node.key} item={n} cite={cite} />
                    ))}
                  </ul>
                </FoldCard>
              )}

              <FoldCard
                id="changes.downstream"
                title="Downstream"
                meta={<>code depending on the changed definitions</>}
              >
                {shell.size > 0 && (
                  <button type="button" className="link-btn small shell-toggle" onClick={() => setShowShell((v) => !v)}>
                    {showShell
                      ? "Hide the application shell"
                      : `Show the application shell (${shell.size}): entry files every screen depends on`}
                  </button>
                )}
                {shown.length === 0 ? (
                  <p className="pad muted small">
                    {report.dependents.length === 0
                      ? "Nothing outside the change depends on the changed definitions."
                      : "Only the application shell depends on the changed definitions."}
                  </p>
                ) : (
                  depthGroups.map((g) => (
                    <div key={g.depth} className="impact-group">
                      <h4>
                        {g.label} <span className="count">{g.items.length}</span>
                      </h4>
                      <ul className="list">
                        {g.items.map((n) => (
                          <NodeRow key={n.node.key} item={n} cite={cite} />
                        ))}
                      </ul>
                    </div>
                  ))
                )}
              </FoldCard>

              <FoldCard id="changes.files" title="Files" meta={<>{report.files.length} changed</>}>
                <ul className="list change-files">
                  {report.files.map((f) => (
                    <li key={f.path} className="list-row">
                      <span className={`change-chip change-${f.status}`}>{f.status}</span>
                      <span
                        className="mono small truncate"
                        title={f.previous_path ? `${f.previous_path} → ${f.path}` : f.path}
                      >
                        {f.path}
                      </span>
                      <span className="mono small change-lines">
                        <span className="add">+{f.additions}</span> <span className="del">−{f.deletions}</span>
                      </span>
                      {!f.analysed && <span className="muted small">not analysed</span>}
                    </li>
                  ))}
                </ul>
              </FoldCard>
            </div>
          </div>
        </>
      )}

      <p className="impact-foot muted small">
        Changed files are analysed at the change&apos;s commits; the rest of the repository at the indexed commit{" "}
        <code>{(report.indexed_sha ?? "").slice(0, 7)}</code>. Risk levels are rules, not predictions.{" "}
        <ConfidenceChip confidence="inferred" /> links are matched by URL or a unique method name.
      </p>
    </div>
  );
}

/** The verdict first: what this change is, why it is (or is not) risky, what passed, what to check. */
export function ReviewSummary({ review, cite }: { review: ChangeReview; cite: CiteBase }) {
  const [done, setDone] = useState<Set<number>>(new Set());
  const fresh = freshnessText(review.freshness);
  return (
    <section className="card review" aria-label="Review summary">
      <header className="review-head">
        <h3>{review.headline}</h3>
        {fresh && <span className={`review-fresh ${review.freshness.stale ? "stale" : ""}`}>{fresh}</span>}
      </header>
      <ul className="review-reasons">
        {review.reasons.map((r) => (
          <li key={r}>
            <Rich text={r} />
          </li>
        ))}
      </ul>
      <div className="review-cols">
        {review.checklist.length > 0 && (
          <div>
            <h4>What to verify</h4>
            <ul className="review-checklist">
              {review.checklist.map((item, i) => (
                <li key={item.text} className={done.has(i) ? "done" : undefined}>
                  <label>
                    <input
                      type="checkbox"
                      checked={done.has(i)}
                      onChange={() =>
                        setDone((d) => {
                          const next = new Set(d);
                          if (next.has(i)) next.delete(i);
                          else next.add(i);
                          return next;
                        })
                      }
                    />
                    <span>
                      <Rich text={item.text} />
                    </span>
                  </label>
                  {item.evidence && <Cite {...cite} path={item.evidence.path} line={item.evidence.line} />}
                </li>
              ))}
            </ul>
          </div>
        )}
        {review.confirmed.length > 0 && (
          <div>
            <h4>Checked and fine</h4>
            <ul className="review-confirmed">
              {review.confirmed.map((c) => (
                <li key={c}>
                  <Icon name="check" size={13} />
                  <span>
                    <Rich text={c} />
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}

const ROUTE_CHANGE: Record<string, string> = {
  added: "added",
  removed: "removed",
  handler_changed: "handler changed",
  reaches_changed: "reaches change",
};

export type CiteBase = Omit<CiteProps, "path" | "line" | "kind" | "base">;

function NodeRow({ item, cite }: { item: ImpactNode; cite: CiteBase }) {
  return (
    <li className="impact-item">
      <div className="list-row impact-row">
        <NodeBadge node={item.node} />
        <span className="node-name">{item.node.name}</span>
        <ConfidenceChip confidence={item.confidence} />
      </div>
      <Cite {...cite} path={item.evidence.path} line={item.evidence.line} kind={item.evidence.kind} />
    </li>
  );
}

function SymbolRow({ symbol: s, untested, cite }: { symbol: ChangedSymbol; untested: boolean; cite: CiteBase }) {
  const [open, setOpen] = useState(false);
  const testFiles = [...new Set(s.tests.map((t) => t.test_file))];
  const removed = s.change === "removed";
  const status = untested
    ? { tone: "warn", text: "untested" }
    : s.covered && !s.node.test && !removed
      ? { tone: "ok", text: testFiles.length ? `tested · ${testFiles.length}` : "tested" }
      : null;
  const detail =
    s.direct_dependents.length > 0 || s.stale_callers.length > 0 || testFiles.length > 0 || s.signature_changed;
  return (
    <li className="impact-item change-symbol">
      <button
        type="button"
        className="list-row impact-row"
        onClick={() => setOpen(!open)}
        aria-expanded={detail ? open : undefined}
        disabled={!detail}
      >
        <span className={`change-chip change-${s.change}`}>{s.change}</span>
        <NodeBadge node={s.node} />
        <span className="node-name">{s.node.name}</span>
        {s.signature_changed && <span className="change-chip change-signature">signature</span>}
        <span className="impact-row-meta muted small">
          {s.dependents > 0 && `${s.dependents} dependent${s.dependents === 1 ? "" : "s"}`}
        </span>
        {status && <span className={`test-chip test-${status.tone}`}>{status.text}</span>}
      </button>
      {s.node.path && <Cite {...cite} path={s.node.path} line={s.node.line} base={removed} />}
      {open && (
        <div className="change-detail">
          {s.signature_changed && (
            <div className="change-signatures mono small">
              <code className="del">{s.signature_before}</code>
              <code className="add">{s.signature_after}</code>
            </div>
          )}
          {s.stale_callers.length > 0 && (
            <>
              <h5 className="impact-warn">Not updated in this change</h5>
              <ul className="list">
                {s.stale_callers.map((n) => (
                  <NodeRow key={n.node.key} item={n} cite={cite} />
                ))}
              </ul>
            </>
          )}
          {s.direct_dependents.length > 0 && (
            <>
              <h5>Direct dependents</h5>
              <ul className="list">
                {s.direct_dependents.map((n) => (
                  <NodeRow key={n.node.key} item={n} cite={cite} />
                ))}
              </ul>
            </>
          )}
          {testFiles.length > 0 && (
            <>
              <h5>Tests reaching it</h5>
              <ul className="list">
                {testFiles.map((t) => (
                  <li key={t} className="list-row mono small">
                    {t}
                    {cite.changed.has(t) && <span className="change-chip change-modified">in this change</span>}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </li>
  );
}
