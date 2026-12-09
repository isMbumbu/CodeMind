"use client";

import { useEffect, useState } from "react";
import { api, type SourceFileContent } from "../lib/api";
import { LazyCodeView as CodeView } from "./LazyCodeView";
import { Icon } from "./Icon";
import { CopyButton, Skeleton } from "./ui";

interface Props {
  repoId: string;
  path: string;
  range: { start: number; end: number } | null;
  onAsk: (question: string) => void;
}

type State = { status: "loading" } | { status: "loaded"; file: SourceFileContent } | { status: "error"; message: string };

/** One indexed file at the indexed commit, with the cited lines marked. */
export function FileView({ repoId, path, range, onAsk }: Props) {
  const [state, setState] = useState<State>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    api.getFile(repoId, path).then(
      (file) => !cancelled && setState({ status: "loaded", file }),
      (err: unknown) => !cancelled && setState({ status: "error", message: err instanceof Error ? err.message : "Could not load the file" }),
    );
    return () => {
      cancelled = true;
    };
  }, [repoId, path]);

  const rangeText = range ? (range.start === range.end ? `line ${range.start}` : `lines ${range.start}–${range.end}`) : null;

  return (
    <div className="view file-view">
      <div className="file-bar">
        <span className="file-path mono" title={path}>
          {path}
        </span>
        {state.status === "loaded" && (
          <span className="file-meta">
            <span>{state.file.language}</span>
            <span>{state.file.line_count.toLocaleString()} lines</span>
            <span>{(state.file.size_bytes / 1024).toFixed(1)} KB</span>
          </span>
        )}
        <span className="file-actions">
          {state.status === "loaded" && <CopyButton text={state.file.content} label="Copy file" />}
          {state.status === "loaded" && state.file.url && (
            <a
              className="icon-btn"
              href={range ? `${state.file.url}#L${range.start}-L${range.end}` : state.file.url}
              target="_blank"
              rel="noreferrer"
              aria-label="Open on GitHub"
              data-tooltip="Open on GitHub"
            >
              <Icon name="external" />
            </a>
          )}
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => onAsk(rangeText ? `Explain ${path}, ${rangeText}.` : `Explain what ${path} does.`)}
          >
            <Icon name="chat" size={14} /> Ask about {rangeText ?? "this file"}
          </button>
        </span>
      </div>
      <div className="file-body">
        {state.status === "loading" && (
          <div className="file-skeleton" aria-label="Loading file">
            {[62, 80, 45, 70, 90, 38, 66, 74].map((w, i) => (
              <Skeleton key={i} width={`${w}%`} height={10} />
            ))}
          </div>
        )}
        {state.status === "error" && (
          <div className="empty-state">
            <Icon name="alert" size={18} />
            <p>{state.message}</p>
          </div>
        )}
        {state.status === "loaded" && (
          <CodeView code={state.file.content} language={state.file.language} startLine={1} highlight={range} scrollToHighlight />
        )}
      </div>
    </div>
  );
}
