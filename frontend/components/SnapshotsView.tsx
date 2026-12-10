"use client";

import { useSnapshots } from "../hooks/useRepoInsights";
import type { Repository } from "../lib/api";
import { relativeTime } from "../lib/format";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

/**
 * Every indexed commit CodeMind keeps for the repository, and which one answers questions now.
 * Investigations always run against the snapshot marked "serving".
 */
export function SnapshotsView({ repo }: { repo: Repository }) {
  const snapshots = useSnapshots(repo.id, repo.indexed_at ?? null);
  const commitUrl = (sha: string) => `${repo.source_url.replace(/\.git$/, "").replace(/\/$/, "")}/commit/${sha}`;

  return (
    <div className="view snapshots">
      <header className="impact-head">
        <div className="impact-title">
          <h2>Snapshots and history</h2>
        </div>
        <p className="muted">
          Each index is tied to an exact commit. CodeMind answers from the snapshot marked serving; a re-index builds
          the next one beside it and switches only when it is complete.
        </p>
      </header>

      {snapshots.status === "error" && (
        <p className="banner" role="alert">
          <Icon name="alert" size={15} /> The snapshots could not be loaded.
        </p>
      )}
      {snapshots.status !== "loaded" && snapshots.status !== "error" && (
        <div className="pad">
          <Skeleton height={44} />
          <Skeleton height={44} />
        </div>
      )}
      {snapshots.status === "loaded" && snapshots.value.length === 0 && (
        <p className="muted pad">No snapshot yet: the first index is still being built.</p>
      )}
      {snapshots.status === "loaded" && snapshots.value.length > 0 && (
        <table className="snapshot-table">
          <thead>
            <tr>
              <th scope="col">Commit</th>
              <th scope="col">State</th>
              <th scope="col" className="num">
                Files
              </th>
              <th scope="col" className="num">
                Chunks
              </th>
              <th scope="col">Search</th>
              <th scope="col">Indexed</th>
            </tr>
          </thead>
          <tbody>
            {snapshots.value.map((s) => (
              <tr key={s.id} className={s.active ? "is-active" : undefined}>
                <td>
                  <a href={commitUrl(s.commit_sha)} target="_blank" rel="noreferrer" className="commit-link">
                    <Icon name="commit" size={13} />
                    <code>{s.commit_sha.slice(0, 7)}</code>
                  </a>
                </td>
                <td>
                  {s.active ? (
                    <span className="tag tag-active">serving</span>
                  ) : s.status === "building" ? (
                    <span className="tag">building</span>
                  ) : (
                    <span className="muted small">kept</span>
                  )}
                </td>
                <td className="num">{s.file_count.toLocaleString()}</td>
                <td className="num">{s.chunk_count.toLocaleString()}</td>
                <td className="small">
                  {s.embedded_at ? "keyword + semantic" : s.status === "ready" ? "keyword" : "—"}
                </td>
                <td className="muted small">
                  <time dateTime={s.indexed_at ?? s.created_at}>{relativeTime(s.indexed_at ?? s.created_at)}</time>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
