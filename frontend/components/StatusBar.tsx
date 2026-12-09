"use client";

import type { Connection } from "../hooks/useReadiness";
import type { Meta, Repository } from "../lib/api";
import { displayState, jobProgress } from "../lib/format";
import { Icon } from "./Icon";

interface Props {
  connection: Connection;
  repo: Repository | null;
  meta: Meta | null;
  lastLatencyMs: number | null;
  onOpenPalette: () => void;
  onOpenSettings: () => void;
}

const CONNECTION_TEXT = { checking: "connecting", ready: "online", degraded: "degraded", offline: "offline" } as const;

/** IDE-style status bar: live facts about the session, nothing decorative. */
export function StatusBar({ connection, repo, meta, lastLatencyMs, onOpenPalette, onOpenSettings }: Props) {
  const state = repo ? displayState(repo) : null;
  return (
    <footer className="statusbar" aria-label="Status">
      <button type="button" className={`sb-item sb-conn sb-${connection.state}`} onClick={onOpenSettings} title="Service health">
        <span className="sb-dot" aria-hidden="true" />
        {CONNECTION_TEXT[connection.state]}
        {connection.state === "degraded" && <span className="sb-dim">· {connection.failing.join(", ")}</span>}
      </button>
      {repo && (
        <>
          <span className="sb-item" title="Indexed commit">
            <Icon name="commit" size={12} />
            {repo.commit_sha?.slice(0, 7) ?? "no commit"}
          </span>
          <span className="sb-item" title="Index size">
            {repo.file_count.toLocaleString()} files · {repo.chunk_count.toLocaleString()} chunks
          </span>
          {state === "indexing" && repo.latest_job && (
            <span className="sb-item sb-warn">
              <span className="spinner small" aria-hidden="true" /> indexing {jobProgress(repo.latest_job)}%
            </span>
          )}
        </>
      )}
      <span className="sb-spacer" />
      {lastLatencyMs !== null && (
        <span className="sb-item" title="Round trip of the last answer, measured in the browser">
          last answer {(lastLatencyMs / 1000).toFixed(2)}s
        </span>
      )}
      {meta && (
        <span className="sb-item" title="Embedding model · chat model (from /api/meta)">
          <Icon name="sparkle" size={11} />
          {meta.embedding_model} · {meta.chat_model}
        </span>
      )}
      <button type="button" className="sb-item sb-palette" onClick={onOpenPalette}>
        ⌘K
      </button>
    </footer>
  );
}
