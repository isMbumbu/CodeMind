"use client";

import type { FilesState } from "../hooks/useRepoFiles";
import type { Repository } from "../lib/api";
import { displayState, jobLabel, jobProgress, relativeTime } from "../lib/format";
import { buildTree, languageBreakdown, type TreeDir } from "../lib/tree";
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
  const topLevel = loadedFiles ? buildTree(loadedFiles).children : [];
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
          <section className="panel">
            <h3 className="panel-h">Languages</h3>
            {files.status === "error" ? (
              <p className="muted small">{files.message}</p>
            ) : !loadedFiles ? (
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
                        <td className="num muted">{l.files} {l.files === 1 ? "file" : "files"}</td>
                        <td className="num mono">{l.share < 0.001 ? "<0.1" : (l.share * 100).toFixed(1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="muted tiny">Share of indexed lines. Files CodeMind skips (binaries, lockfiles, vendored code) are not counted.</p>
              </>
            )}
          </section>

          <section className="panel">
            <h3 className="panel-h">Structure</h3>
            {!loadedFiles ? (
              <Skeleton height={8} />
            ) : (
              <ul className="structure">
                {topLevel.map((node) => (
                  <li key={node.path}>
                    {node.kind === "dir" ? (
                      <span className="structure-row">
                        <Icon name="folder" size={14} />
                        <span className="mono">{node.name}/</span>
                        <span className="muted num">{(node as TreeDir).fileCount} files</span>
                      </span>
                    ) : (
                      <button type="button" className="structure-row link" onClick={() => onOpenFile(node.path)}>
                        <Icon name="file" size={14} />
                        <span className="mono">{node.name}</span>
                        <span className="muted num">{node.file.line_count.toLocaleString()} lines</span>
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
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
                      <Icon name="file" size={14} />
                      <span className="mono path">{f.path}</span>
                      <span className="muted">{f.language}</span>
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
