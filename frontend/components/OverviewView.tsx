"use client";

import type { FilesState } from "../hooks/useRepoFiles";
import type { Job, Repository } from "../lib/api";
import { displayState, jobLabel, jobProgress, relativeTime } from "../lib/format";
import { languageBreakdown } from "../lib/tree";
import { CodebaseMap } from "./CodebaseMap";
import { ConnectRepoForm } from "./ConnectRepoForm";
import { Icon } from "./Icon";
import { Skeleton, StateDot } from "./ui";

interface Props {
  repo: Repository | null;
  loaded: boolean;
  files: FilesState;
  onIndex: (url: string) => Promise<boolean>;
  onReindex: () => void;
  onDelete: () => void;
  onOpenFile: (path: string) => void;
  onAsk: () => void;
}

// Stable, distinguishable colours for the language bar (validated against the dark surface).
const LANGUAGE_COLORS = ["#b5e655", "#5fb3f5", "#e7a94b", "#c08cf0", "#4fd1b5", "#ef7d7d", "#9aa3a0"];

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function duration(from: string, to: string): string {
  const s = Math.max(0, (new Date(to).getTime() - new Date(from).getTime()) / 1000);
  return s < 60 ? `${s.toFixed(1)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

/** The last indexing run, from the job's own timestamps and counters. */
function Pipeline({ job }: { job: Job }) {
  const steps: { label: string; at: string | null; detail?: string; state: "done" | "active" | "failed" | "todo" }[] = [
    { label: "queued", at: job.created_at, state: "done" },
    {
      label: "run",
      at: job.started_at,
      detail: job.started_at ? `waited ${duration(job.created_at, job.started_at)}` : undefined,
      state: job.started_at ? (job.finished_at ? "done" : "active") : "todo",
    },
    {
      label: job.status === "failed" ? "failed" : "finished",
      at: job.finished_at,
      detail:
        job.finished_at && job.started_at
          ? `took ${duration(job.started_at, job.finished_at)} · ${job.files_indexed} files · ${job.chunks_embedded}/${job.chunks_total} chunks indexed` +
            (job.chunks_reused ? ` · ${job.chunks_reused} vectors reused (${job.files_reused} unchanged files)` : "")
          : undefined,
      state: job.finished_at ? (job.status === "failed" ? "failed" : "done") : "todo",
    },
  ];
  return (
    <ol className="pipeline">
      {steps.map((s) => (
        <li key={s.label} className={`pl-step pl-${s.state}`}>
          <span className="pl-node" aria-hidden="true" />
          <span className="pl-label">{s.label}</span>
          <span className="pl-time mono">{s.at ? clock(s.at) : "—"}</span>
          {s.detail && <span className="pl-detail">{s.detail}</span>}
        </li>
      ))}
    </ol>
  );
}

function Stat({ label, value, mono = false }: { label: string; value: React.ReactNode; mono?: boolean }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className={`stat-value ${mono ? "mono" : ""}`}>{value}</div>
    </div>
  );
}

const STATE_TEXT = { ready: "Indexed", indexing: "Indexing", failed: "Failed", pending: "Pending" } as const;

export function OverviewView({ repo, loaded, files, onIndex, onReindex, onDelete, onOpenFile, onAsk }: Props) {
  if (!repo) {
    if (!loaded)
      return (
        <div className="view overview">
          <Skeleton width="40%" height={20} />
        </div>
      );
    return (
      <div className="view onboarding">
        <div className="onboarding-card">
          <span className="brand-mark large" aria-hidden="true">
            <Icon name="logo" size={20} />
          </span>
          <h2>Index your first repository</h2>
          <p>
            CodeMind clones a public GitHub repository at its current commit, splits the code into chunks and embeds
            them. Answers then cite the exact files and lines they are based on.
          </p>
          <ConnectRepoForm onSubmit={onIndex} variant="hero" autoFocus />
        </div>
      </div>
    );
  }

  const state = displayState(repo);
  const job = repo.latest_job;
  const loadedFiles = files.status === "loaded" ? files.files : null;
  const languages = loadedFiles ? languageBreakdown(loadedFiles) : [];
  const shown = languages.slice(0, 6);
  const otherShare = languages.slice(6).reduce((sum, l) => sum + l.share, 0);
  const totalLines = loadedFiles?.reduce((sum, f) => sum + f.line_count, 0) ?? null;
  const colorOf = (language: string) => {
    const i = shown.findIndex((l) => l.language === language);
    return LANGUAGE_COLORS[i === -1 ? 6 : i];
  };
  const largest = loadedFiles ? [...loadedFiles].sort((a, b) => b.line_count - a.line_count).slice(0, 6) : [];

  return (
    <div className="view overview">
      <section className="ov-header">
        <div>
          <div className="ov-title">
            <h2>{repo.full_name}</h2>
            <span className={`badge badge-${state}`}>
              <StateDot state={state} />
              {STATE_TEXT[state]}
            </span>
          </div>
          <p className="muted small">
            <a href={repo.source_url} target="_blank" rel="noreferrer">
              {repo.source_url.replace("https://", "")}
            </a>
            {repo.indexed_at && <> · indexed {relativeTime(repo.indexed_at)}</>}
          </p>
        </div>
        <div className="ov-actions">
          <button type="button" className="btn" onClick={onReindex} disabled={state === "indexing"}>
            <Icon name="refresh" size={14} /> Re-index
          </button>
          <button type="button" className="btn btn-danger-ghost" onClick={onDelete}>
            <Icon name="trash" size={14} /> Delete
          </button>
          <button type="button" className="btn btn-primary" onClick={onAsk} disabled={repo.status !== "ready"}>
            <Icon name="chat" size={14} /> Ask a question
          </button>
        </div>
      </section>

      {job && state === "indexing" && (
        <section className="panel job" aria-live="polite">
          <div className="job-row">
            <span className="spinner" aria-hidden="true" />
            <span>{jobLabel(job)}</span>
            <span className="mono muted">{jobProgress(job)}%</span>
          </div>
          <div className="progress" role="progressbar" aria-valuenow={jobProgress(job)} aria-valuemin={0} aria-valuemax={100} aria-label="Indexing progress">
            <span style={{ width: `${jobProgress(job)}%` }} />
          </div>
          {repo.status === "ready" && <p className="muted small">Answers keep using the previous index until this one finishes.</p>}
        </section>
      )}

      {job?.status === "failed" && (
        <section className="panel notice-error" role="alert">
          <Icon name="alert" size={16} />
          <div>
            <strong>The last indexing run failed.</strong> {job.error}
            {repo.status === "ready" && <div className="muted small">Answers still use the previous index.</div>}
          </div>
        </section>
      )}

      <section className="stats" aria-label="Index statistics">
        <Stat label="Indexed commit" value={repo.commit_sha?.slice(0, 7) ?? "—"} mono />
        <Stat label="Files" value={repo.file_count.toLocaleString()} />
        <Stat label="Code chunks" value={repo.chunk_count.toLocaleString()} />
        <Stat label="Indexed lines" value={totalLines === null ? <Skeleton width={60} height={16} /> : totalLines.toLocaleString()} />
        <Stat label="Last indexed" value={relativeTime(repo.indexed_at)} />
      </section>

      {repo.status === "ready" && (
        <div className="ov-grid">
          <section className="panel span-2 panel-flush">
            <header className="panel-bar">
              <h3 className="panel-h">Codebase map</h3>
              {loadedFiles && (
                <div className="legend">
                  {shown.map((l, i) => (
                    <span key={l.language}>
                      <span className="swatch" style={{ background: LANGUAGE_COLORS[i] }} aria-hidden="true" />
                      {l.language}
                    </span>
                  ))}
                  {otherShare > 0 && (
                    <span>
                      <span className="swatch" style={{ background: LANGUAGE_COLORS[6] }} aria-hidden="true" />
                      other
                    </span>
                  )}
                </div>
              )}
            </header>
            {files.status === "error" ? (
              <p className="muted small pad">{files.message}</p>
            ) : !loadedFiles ? (
              <div className="pad">
                <Skeleton height={260} />
              </div>
            ) : (
              <CodebaseMap files={loadedFiles} colorOf={colorOf} onOpen={onOpenFile} />
            )}
          </section>

          <section className="panel">
            <h3 className="panel-h">Languages</h3>
            {!loadedFiles ? (
              <Skeleton height={8} />
            ) : (
              <>
                <div className="lang-bar" aria-hidden="true">
                  {shown.map((l, i) => (
                    <span key={l.language} style={{ width: `${l.share * 100}%`, background: LANGUAGE_COLORS[i] }} />
                  ))}
                  {otherShare > 0 && <span style={{ width: `${otherShare * 100}%`, background: LANGUAGE_COLORS[6] }} />}
                </div>
                <table className="lang-table">
                  <caption className="sr-only">Indexed lines by language</caption>
                  <thead className="sr-only">
                    <tr>
                      <th>Language</th>
                      <th>Files</th>
                      <th>Share of lines</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((l, i) => (
                      <tr key={l.language}>
                        <td>
                          <span className="swatch" style={{ background: LANGUAGE_COLORS[i] }} aria-hidden="true" />
                          {l.language}
                        </td>
                        <td className="num muted">
                          {l.files} {l.files === 1 ? "file" : "files"}
                        </td>
                        <td className="num mono">{l.share < 0.001 ? "<0.1" : (l.share * 100).toFixed(1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </section>

          <section className="panel">
            <h3 className="panel-h">Last indexing run</h3>
            {job ? <Pipeline job={job} /> : <p className="muted small">No indexing run recorded.</p>}
          </section>

          <section className="panel span-2">
            <h3 className="panel-h">Largest files</h3>
            {!loadedFiles ? (
              <Skeleton height={8} />
            ) : (
              <ul className="largest">
                {largest.map((f) => (
                  <li key={f.path}>
                    <button type="button" className="structure-row link" onClick={() => onOpenFile(f.path)}>
                      <span className="swatch" style={{ background: colorOf(f.language) }} aria-hidden="true" />
                      <span className="mono path">{f.path}</span>
                      <span className="muted">{f.language}</span>
                      <span className="size-bar" aria-hidden="true">
                        <span style={{ width: `${(f.line_count / (largest[0]?.line_count || 1)) * 100}%` }} />
                      </span>
                      <span className="muted num">{f.line_count.toLocaleString()} lines</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
