import { isActive, type Repository } from "../lib/api";
import { displayState, jobLabel, jobProgress, relativeTime } from "../lib/format";

interface Props {
  repo: Repository;
  onReindex: () => void;
  onDelete: () => void;
  onClearChat: (() => void) | null;
}

export function RepoHeader({ repo, onReindex, onDelete, onClearChat }: Props) {
  const job = repo.latest_job;
  const active = isActive(job);
  const state = displayState(repo);

  return (
    <div className="repo-header">
      <div className="repo-title">
        <a href={repo.source_url} target="_blank" rel="noreferrer" className="repo-link">
          {repo.full_name}
        </a>
        {repo.commit_sha && (
          <a
            className="sha"
            href={`${repo.source_url}/tree/${repo.commit_sha}`}
            target="_blank"
            rel="noreferrer"
            title={`Indexed commit ${repo.commit_sha}`}
          >
            {repo.commit_sha.slice(0, 7)}
          </a>
        )}
        <span className={`state state-${state}`} role="status">
          {job ? jobLabel(job) : "Not indexed"}
        </span>
      </div>
      <div className="repo-actions">
        {repo.status === "ready" && (
          <span className="repo-stats">
            {repo.file_count.toLocaleString()} files · {repo.chunk_count.toLocaleString()} chunks · indexed{" "}
            {relativeTime(repo.indexed_at)}
          </span>
        )}
        {onClearChat && (
          <button type="button" className="ghost" onClick={onClearChat}>
            Clear chat
          </button>
        )}
        <button type="button" className="ghost" onClick={onReindex} disabled={active}>
          Re-index
        </button>
        <button type="button" className="ghost danger" onClick={onDelete} disabled={active}>
          Delete
        </button>
      </div>
      {active && job && (
        <div
          className="progress"
          role="progressbar"
          aria-label="Indexing progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={jobProgress(job)}
        >
          <div className="progress-bar" style={{ width: `${jobProgress(job)}%` }} />
        </div>
      )}
      {!active && job?.status === "failed" && (
        <div className="notice error" role="alert">
          <b>{repo.status === "ready" ? "The last re-index failed." : "Indexing failed."}</b>{" "}
          {job.error ?? "Unknown error."}
          {repo.status === "ready" && " Answers still use the previously indexed commit."}
        </div>
      )}
    </div>
  );
}
