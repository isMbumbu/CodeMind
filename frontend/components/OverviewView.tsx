"use client";

import { useMemo, type ReactNode } from "react";
import { useResource } from "../hooks/useResource";
import { KnowledgeGraph, SymbolKinds, type GraphAction } from "./KnowledgeGraph";
import {
  useJobEstimate,
  useSnapshots,
  useStack,
} from "../hooks/useRepoInsights";
import type { FilesState } from "../hooks/useRepoFiles";
import {
  conventionalEntryPoints,
  formatDuration,
  isTestPath,
  moduleOf,
  summarizeModules,
  type ModuleSummary,
  type StackCategory,
} from "../lib/analysis";
import { api, type GraphSummary, type Job, type Repository } from "../lib/api";
import { displayState, relativeTime, searchMode } from "../lib/format";
import { languageBreakdown } from "../lib/tree";
import { CodebaseMap } from "./CodebaseMap";
import { FoldCard } from "./FoldCard";
import { ConnectRepoForm } from "./ConnectRepoForm";
import { SignInCard } from "./SignIn";
import { canIndex, useMe } from "../hooks/useSession";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

interface Props {
  repo: Repository | null;
  loaded: boolean;
  files: FilesState;
  onIndex: (url: string) => Promise<boolean>;
  onReindex: () => void;
  onDelete: () => void;
  onOpenFile: (path: string) => void;
  onAsk: () => void;
  onOpenModule: (module: string) => void;
  /** The investigation input: the most prominent thing on a repository's overview. */
  investigate?: ReactNode;
  /** A file picked in the graph preview: open its change impact. */
  onOpenImpact?: (path: string) => void;
  onGraphAction?: (action: GraphAction) => void;
}

// Distinguishable on the dark surface; the last one is "other".
export const LANGUAGE_COLORS = [
  "#b5e853",
  "#6aaef0",
  "#e7a94b",
  "#c39af0",
  "#4fcfb4",
  "#ef8585",
  "#8d96a3",
];

const STATUS: Record<
  ReturnType<typeof displayState>,
  { label: string; tone: string }
> = {
  ready: { label: "Completed", tone: "ok" },
  indexing: { label: "Processing", tone: "busy" },
  failed: { label: "Failed", tone: "err" },
  pending: { label: "Pending", tone: "idle" },
};

const STAGES = [
  { key: "queued", label: "Queued" },
  { key: "cloning", label: "Clone" },
  { key: "parsing", label: "Parse & chunk" },
  { key: "embedding", label: "Embed" },
  { key: "succeeded", label: "Ready" },
] as const;

function stageState(
  job: Job,
  index: number,
): "done" | "active" | "failed" | "todo" {
  const order = STAGES.map((s) => s.key as string);
  if (job.status === "succeeded") return "done";
  if (job.status === "failed") {
    // A failed job does not record its stage; infer the furthest one its counters prove it reached.
    const reached = job.chunks_total > 0 ? 3 : job.started_at ? 1 : 0;
    return index < reached ? "done" : index === reached ? "failed" : "todo";
  }
  const current = order.indexOf(job.status);
  return index < current ? "done" : index === current ? "active" : "todo";
}

function seconds(from: string, to: string | null): number {
  return Math.max(
    0,
    ((to ? new Date(to).getTime() : Date.now()) - new Date(from).getTime()) /
      1000,
  );
}

function IndexingCard({ repo, job }: { repo: Repository; job: Job }) {
  const estimate = useJobEstimate(job);
  const running = job.status !== "succeeded" && job.status !== "failed";
  const pct = job.chunks_total
    ? Math.round((100 * job.chunks_embedded) / job.chunks_total)
    : 0;
  return (
    <section
      className={`card idx ${job.status === "failed" ? "idx-failed" : ""}`}
      aria-live="polite"
      aria-label="Indexing"
    >
      <header className="card-head">
        <h3>
          {running
            ? "Indexing in progress"
            : job.status === "failed"
              ? "Last indexing run failed"
              : "Last indexing run"}
        </h3>
        <span className="card-meta">
          {job.started_at
            ? running
              ? `running for ${formatDuration(seconds(job.started_at, null))}`
              : `took ${formatDuration(seconds(job.started_at, job.finished_at))} · ${relativeTime(job.finished_at)}`
            : `queued ${relativeTime(job.created_at)}`}
        </span>
      </header>
      <ol className="stages">
        {STAGES.map((s, i) => (
          <li key={s.key} className={`stage stage-${stageState(job, i)}`}>
            <span className="stage-dot" aria-hidden="true" />
            <span className="stage-label">{s.label}</span>
          </li>
        ))}
      </ol>
      {job.status === "embedding" && (
        <div className="idx-progress">
          <div
            className="bar"
            role="progressbar"
            aria-valuenow={pct}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Embedding progress"
          >
            <span style={{ width: `${Math.max(pct, 2)}%` }} />
          </div>
          <div className="idx-numbers">
            <span>
              <b className="num">{job.chunks_embedded.toLocaleString()}</b> of{" "}
              {job.chunks_total.toLocaleString()} chunks
              {job.chunks_reused
                ? ` · ${job.chunks_reused.toLocaleString()} reused`
                : ""}
            </span>
            <span className="muted">
              {estimate
                ? `${estimate.perSecond.toFixed(1)} chunks/s · about ${formatDuration(estimate.seconds)} left`
                : "measuring speed…"}
            </span>
          </div>
        </div>
      )}
      {job.status === "failed" && (
        <p className="idx-error" role="alert">
          <Icon name="alert" size={14} /> {job.error ?? "Indexing failed."}
        </p>
      )}
      {searchMode(repo) === "keyword" && (
        <p className="idx-note idx-note-ok">
          <Icon name="search" size={13} />
          {running
            ? "Already searchable: questions are answered with keyword search now, and switch to semantic search when embedding finishes."
            : "The files were read, so questions still work with keyword search. Re-index to finish semantic search."}
        </p>
      )}
      {running && searchMode(repo) === "semantic" && repo.commit_sha && (
        <p className="idx-note">
          Answers keep using commit <code>{repo.commit_sha.slice(0, 7)}</code>{" "}
          with semantic search until this run finishes.
        </p>
      )}
    </section>
  );
}

function Metric({
  label,
  value,
  hint,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="metric">
      <div className="metric-label">{label}</div>
      <div className="metric-value">{value}</div>
      <div className="metric-hint">{hint ?? " "}</div>
    </div>
  );
}

const CATEGORY_LABEL: Record<StackCategory, string> = {
  framework: "Frameworks",
  data: "Data",
  testing: "Testing",
  tooling: "Tooling",
};

export function OverviewView({
  repo,
  loaded,
  files,
  onIndex,
  onReindex,
  onDelete,
  onOpenFile,
  onAsk,
  onOpenModule,
  investigate,
  onOpenImpact,
  onGraphAction,
}: Props) {
  const me = useMe();
  const loadedFiles = files.status === "loaded" ? files.files : null;
  const stack = useStack(repo?.id ?? null, loadedFiles);
  const snapshots = useSnapshots(repo?.id ?? null, repo?.indexed_at ?? null);
  const graphReady = !!repo && !!(repo.active_snapshot_id ?? (repo.status === "ready" && repo.commit_sha));
  const graph = useResource<GraphSummary>(graphReady && repo ? `${repo.id}|${repo.commit_sha ?? ""}` : null, () =>
    api.graph(repo!.id),
  );
  const insights = useMemo(() => {
    if (!loadedFiles) return null;
    const modules = summarizeModules(loadedFiles);
    return {
      languages: languageBreakdown(loadedFiles),
      modules,
      entries: conventionalEntryPoints(loadedFiles),
      lines: loadedFiles.reduce((s, f) => s + f.line_count, 0),
      tests: loadedFiles.filter((f) => isTestPath(f.path)).length,
      sourceModules: modules.filter((m) => m.kind === "source").length,
    };
  }, [loadedFiles]);

  if (!repo) {
    if (!loaded)
      return (
        <div className="view ov">
          <Skeleton width="40%" height={20} />
        </div>
      );
    return (
      <div className="view onboarding">
        <div className="onboarding-card">
          <span className="brand-mark large" aria-hidden="true">
            <Icon name="logo" size={20} />
          </span>
          <h2>Connect a repository</h2>
          <p>
            CodeMind indexes a public GitHub repository at its current commit.
            Every answer and analysis then points to the exact files and lines
            it is based on.
          </p>
          {canIndex(me) ? (
            <ConnectRepoForm onSubmit={onIndex} variant="hero" autoFocus />
          ) : (
            <SignInCard
              title="Sign in to index a repository"
              message="Anonymous visitors can ask about the demo repositories. Sign in with GitHub to index your own."
            />
          )}
        </div>
      </div>
    );
  }

  const state = displayState(repo);
  const status = STATUS[state];
  const job = repo.latest_job;
  const hasIndex = Boolean(
    repo.active_snapshot_id ?? (repo.status === "ready" && repo.commit_sha),
  );
  const [owner, name = owner] = repo.full_name.split("/");
  const shownLanguages = insights?.languages.slice(0, 6) ?? [];
  const otherShare =
    insights?.languages.slice(6).reduce((s, l) => s + l.share, 0) ?? 0;
  const colorOf = (language: string) => {
    const i = shownLanguages.findIndex((l) => l.language === language);
    return LANGUAGE_COLORS[i === -1 ? 6 : i];
  };
  const notYet = <span className="metric-na">—</span>;
  const metric = (value: number | undefined) =>
    !hasIndex ? (
      notYet
    ) : value === undefined ? (
      <Skeleton width={56} height={18} />
    ) : (
      value.toLocaleString()
    );

  return (
    <div className="view ov">
      <header className="ov-head">
        <div className="ov-identity">
          <span className="repo-avatar" aria-hidden="true">
            {name.slice(0, 1).toUpperCase()}
          </span>
          <div className="ov-titles">
            <h1 className="ov-name">
              <span className="ov-owner">{owner} /</span> {name}
            </h1>
            <div className="ov-sub">
              <span className={`state-pill state-${status.tone}`}>
                <span className="state-dot" aria-hidden="true" />
                {status.label}
              </span>
              {repo.commit_sha && (
                <span className="sha-chip" title="Indexed commit">
                  <Icon name="commit" size={12} />{" "}
                  <code>{repo.commit_sha.slice(0, 7)}</code>
                </span>
              )}
              {repo.is_demo && (
                <span
                  className="tag"
                  title="A demo repository: anyone can ask about it"
                >
                  demo
                </span>
              )}
              {repo.private && (
                <span
                  className="tag tag-private"
                  title="Private: visible only to you, and never sent to a hosted AI model"
                >
                  <Icon name="lock" size={10} /> private
                </span>
              )}
              {repo.indexed_at && (
                <span className="muted">
                  indexed {relativeTime(repo.indexed_at)}
                </span>
              )}
              <a
                href={repo.source_url}
                target="_blank"
                rel="noreferrer"
                className="ov-link"
              >
                <Icon name="github" size={13} /> GitHub
              </a>
            </div>
          </div>
        </div>
        <div className="ov-actions">
          {repo.can_manage !== false && (
            <>
              <button
                type="button"
                className="btn btn-quiet"
                onClick={onDelete}
                disabled={state === "indexing"}
              >
                <Icon name="trash" size={14} /> Delete
              </button>
              <button
                type="button"
                className="btn"
                onClick={onReindex}
                disabled={state === "indexing"}
              >
                <Icon name="refresh" size={14} /> Re-index
              </button>
            </>
          )}
          <button
            type="button"
            className="btn btn-primary"
            onClick={onAsk}
            disabled={!hasIndex}
          >
            <Icon name="chat" size={14} /> Ask CodeMind
          </button>
        </div>
      </header>

      {job && (state !== "ready" || job.status === "failed") && (
        <IndexingCard repo={repo} job={job} />
      )}

      {investigate}

      <section className="metrics" aria-label="Repository metrics">
        <Metric
          label="Files indexed"
          value={hasIndex ? repo.file_count.toLocaleString() : notYet}
        />
        <Metric label="Lines of code" value={metric(insights?.lines)} />
        <Metric
          label="Source modules"
          value={metric(insights?.sourceModules)}
          hint={hasIndex ? "by directory" : undefined}
        />
        <Metric label="Languages" value={metric(insights?.languages.length)} />
        <Metric
          label="Test files"
          value={metric(insights?.tests)}
          hint={
            hasIndex && insights && repo.file_count
              ? `${Math.round((100 * insights.tests) / repo.file_count)}% of files`
              : undefined
          }
        />
        <Metric
          label="Chunks"
          value={hasIndex ? repo.chunk_count.toLocaleString() : notYet}
        />
      </section>
      {!hasIndex && (
        <p className="ov-empty-note">
          {state === "failed"
            ? "There is no index yet. Resolve the error above and re-index to see this repository's structure."
            : "Metrics appear as soon as the files have been read, usually within seconds. Nothing is shown until it is measured."}
        </p>
      )}

      {hasIndex && (
        <div className="ov-dash">
          <KnowledgeGraph
            graph={graph}
            onOpenImpact={(path) => onOpenImpact?.(path)}
            onAction={(action) => onGraphAction?.(action)}
          />
          <SymbolKinds graph={graph} />
        </div>
      )}

      {hasIndex && (
        <FoldCard
          id="overview.map"
          title="Codebase map"
          className="ov-map ov-map-hero"
          meta={
            <>
              files grouped by module · area is lines of code · colour is
              language
            </>
          }
        >
          {!loadedFiles ? (
            <div className="pad">
              <Skeleton height={380} />
            </div>
          ) : (
            <CodebaseMap
              files={loadedFiles}
              colorOf={colorOf}
              onOpen={onOpenFile}
              groupOf={moduleOf}
              onOpenGroup={onOpenModule}
            />
          )}
        </FoldCard>
      )}

      {hasIndex && (
        <div className="ov-cards">
          <div className="ov-col">
            <FoldCard
              id="overview.modules"
              title="Modules"
              className="ov-modules"
              meta={<>grouped by directory · by lines</>}
            >
              {!insights ? (
                <div className="pad">
                  <Skeleton height={140} />
                </div>
              ) : (
                <table className="table">
                  <thead>
                    <tr>
                      <th>Module</th>
                      <th className="hide-sm">Kind</th>
                      <th className="right">Files</th>
                      <th className="w-bar">Lines</th>
                    </tr>
                  </thead>
                  <tbody>
                    {insights.modules.slice(0, 10).map((m: ModuleSummary) => (
                      <tr key={m.name}>
                        <td>
                          <button
                            type="button"
                            className="row-link"
                            onClick={() => onOpenModule(m.name)}
                          >
                            <span
                              className="swatch"
                              style={{ background: colorOf(m.mainLanguage) }}
                              aria-hidden="true"
                            />
                            <code>{m.name}</code>
                          </button>
                        </td>
                        <td className="hide-sm">
                          <span className={`tag tag-${m.kind}`}>{m.kind}</span>
                        </td>
                        <td className="right num muted">{m.files}</td>
                        <td>
                          <span className="cell-bar">
                            <span className="bar-track" aria-hidden="true">
                              <span
                                style={{
                                  width: `${(m.lines / (insights.modules[0]?.lines || 1)) * 100}%`,
                                }}
                              />
                            </span>
                            <span className="num">
                              {m.lines.toLocaleString()}
                            </span>
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {insights && insights.modules.length > 10 && (
                <footer className="card-foot">
                  <span className="muted">
                    {insights.modules.length - 10} smaller modules not shown
                  </span>
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => onOpenModule("")}
                  >
                    Open architecture →
                  </button>
                </footer>
              )}
            </FoldCard>
            <FoldCard
              id="overview.stack"
              title="Stack"
              label="Technology stack"
              className=""
              meta={<>from dependency manifests</>}
            >
              {stack.status !== "loaded" ? (
                <div className="pad">
                  <Skeleton height={48} />
                </div>
              ) : stack.value.length === 0 ? (
                <p className="pad muted small">
                  No recognised frameworks are declared in an indexed manifest.
                </p>
              ) : (
                <div className="stack">
                  {(Object.keys(CATEGORY_LABEL) as StackCategory[]).map(
                    (cat) => {
                      const items = stack.value.filter(
                        (s) => s.category === cat,
                      );
                      if (!items.length) return null;
                      return (
                        <div key={cat} className="stack-row">
                          <span className="stack-cat">
                            {CATEGORY_LABEL[cat]}
                          </span>
                          <span className="stack-items">
                            {items.map((s) => (
                              <span
                                key={s.name}
                                className="pill"
                                title={`Declared in ${s.evidence}`}
                              >
                                {s.name}
                              </span>
                            ))}
                          </span>
                        </div>
                      );
                    },
                  )}
                  <p className="stack-src">
                    Declared in{" "}
                    {[...new Set(stack.value.map((s) => s.evidence))].map(
                      (p, i) => (
                        <span key={p}>
                          {i > 0 && ", "}
                          <button
                            type="button"
                            className="text-link"
                            onClick={() => onOpenFile(p)}
                          >
                            <code>{p}</code>
                          </button>
                        </span>
                      ),
                    )}
                  </p>
                </div>
              )}
            </FoldCard>
          </div>
          <div className="ov-col">
            <FoldCard
              id="overview.languages"
              title="Languages"
              className=""
              meta={<>share of lines</>}
            >
              {!insights ? (
                <div className="pad">
                  <Skeleton height={60} />
                </div>
              ) : (
                <div className="pad">
                  <div className="lang-bar" aria-hidden="true">
                    {shownLanguages.map((l, i) => (
                      <span
                        key={l.language}
                        style={{
                          width: `${l.share * 100}%`,
                          background: LANGUAGE_COLORS[i],
                        }}
                      />
                    ))}
                    {otherShare > 0 && (
                      <span
                        style={{
                          width: `${otherShare * 100}%`,
                          background: LANGUAGE_COLORS[6],
                        }}
                      />
                    )}
                  </div>
                  <ul className="lang-list">
                    {shownLanguages.map((l, i) => (
                      <li key={l.language}>
                        <span
                          className="swatch"
                          style={{ background: LANGUAGE_COLORS[i] }}
                          aria-hidden="true"
                        />
                        <span className="lang-name">{l.language}</span>
                        <span className="muted num">
                          {l.files} {l.files === 1 ? "file" : "files"}
                        </span>
                        <span className="num lang-pct">
                          {l.share < 0.001
                            ? "<0.1"
                            : (l.share * 100).toFixed(1)}
                          %
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </FoldCard>
            <FoldCard
              id="overview.entry"
              title="Entry points"
              className=""
              meta={<>by naming convention</>}
            >
              {!insights ? (
                <div className="pad">
                  <Skeleton height={40} />
                </div>
              ) : insights.entries.length === 0 ? (
                <p className="pad muted small">
                  No conventional entry-point files (main.py, index.ts,
                  app/page.tsx…) were found.
                </p>
              ) : (
                <ul className="list">
                  {insights.entries.map((e) => (
                    <li key={e.path}>
                      <button
                        type="button"
                        className="list-row"
                        onClick={() => onOpenFile(e.path)}
                      >
                        <Icon name="file" size={13} />
                        <code className="path">{e.path}</code>
                        <span className="list-end muted small">{e.reason}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </FoldCard>
          </div>
          <div className="ov-col">
            <FoldCard
              id="overview.history"
              title="Index history"
              className="ov-history"
              meta={<>indexed commits kept</>}
            >
              {snapshots.status !== "loaded" ? (
                <div className="pad">
                  <Skeleton height={40} />
                </div>
              ) : (
                <ul className="list">
                  {snapshots.value.map((s) => (
                    <li key={s.id} className="list-row static">
                      <Icon name="commit" size={13} />
                      <code>{s.commit_sha.slice(0, 7)}</code>
                      <span className="muted small">
                        {s.status === "building"
                          ? "building…"
                          : `${s.file_count.toLocaleString()} files · ${s.chunk_count.toLocaleString()} chunks`}
                      </span>
                      <span className="list-end">
                        {s.active && (
                          <span className="tag tag-active">serving</span>
                        )}
                        <span className="muted small">
                          {relativeTime(s.indexed_at ?? s.created_at)}
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {job?.status === "succeeded" && (
                <footer className="card-foot">
                  <span className="muted">
                    Last run {relativeTime(job.finished_at)}
                    {job.started_at &&
                      job.finished_at &&
                      ` · took ${formatDuration(seconds(job.started_at, job.finished_at))}`}
                    {job.chunks_reused
                      ? job.chunks_reused === job.chunks_total
                        ? " · already up to date"
                        : ` · ${job.chunks_reused.toLocaleString()} vectors reused`
                      : ""}
                  </span>
                </footer>
              )}
            </FoldCard>
          </div>
        </div>
      )}
    </div>
  );
}
