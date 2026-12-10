"use client";

import { useEffect, useRef, useState } from "react";
import type { Message } from "../hooks/useConversations";
import type { Citation, Meta, Repository } from "../lib/api";
import { relativeTime } from "../lib/format";
import { RetrievalBadge } from "./RetrievalBadge";
import { LazyCodeView as CodeView } from "./LazyCodeView";
import { Icon } from "./Icon";
import { ScoreChart } from "./ScoreChart";
import { IconButton } from "./ui";

type Answer = Extract<Message, { role: "assistant" }>;

interface Props {
  repo: Repository | null;
  meta: Meta | null;
  answer: Answer | null;
  activeCitation: number | null;
  languageOf: (path: string) => string | undefined;
  onSelectCitation: (index: number | null) => void;
  onOpenFile: (path: string, range?: { start: number; end: number }) => void;
  onClose: () => void;
}

function SourceCard({
  citation,
  index,
  active,
  language,
  onToggle,
  onOpen,
}: {
  citation: Citation;
  index: number;
  active: boolean;
  language?: string;
  onToggle: () => void;
  onOpen: () => void;
}) {
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!active || !card.current) return;
    card.current.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    card.current.classList.remove("flash");
    void card.current.offsetWidth; // restart the highlight animation
    card.current.classList.add("flash");
  }, [active]);

  const keyword = citation.score === null;
  const slash = citation.path.lastIndexOf("/");
  const name = citation.path.slice(slash + 1);
  const dir = slash > 0 ? citation.path.slice(0, slash + 1) : "";
  const bodyId = `source-body-${index}`;

  const lines =
    citation.start_line === citation.end_line
      ? `L${citation.start_line}`
      : `L${citation.start_line}–${citation.end_line}`;

  return (
    <section
      ref={card}
      className={`source ${active ? "active" : ""}`}
      aria-label={`Source ${index + 1}: ${citation.path}`}
    >
      <div className="source-row">
        <button
          type="button"
          className="source-head"
          onClick={onToggle}
          aria-expanded={active}
          aria-controls={bodyId}
          title={`${citation.path}, lines ${citation.start_line}–${citation.end_line}`}
        >
          <span className="source-num">{index + 1}</span>
          <FileBadge path={citation.path} />
          <span className="source-file">
            <span className="source-name">{name}</span>
            {dir && (
              <span className="source-dir" title={citation.path}>
                <bdi>{dir}</bdi>
              </span>
            )}
          </span>
          <span className="source-lines">{lines}</span>
          {keyword ? (
            <span className="source-score is-keyword" title="Keyword match">
              kw
            </span>
          ) : (
            <span
              className="source-score"
              title={`Cosine similarity ${citation.score?.toFixed(3)} (0–1): how close this excerpt is to the question`}
            >
              <span className="source-meter" aria-hidden="true">
                <span
                  style={{
                    width: `${Math.max(0, Math.min(1, citation.score ?? 0)) * 100}%`,
                  }}
                />
              </span>
              {citation.score?.toFixed(2)}
            </span>
          )}
        </button>
        <button
          type="button"
          className="source-open"
          onClick={onOpen}
          aria-label={`Open ${citation.path} at lines ${citation.start_line} to ${citation.end_line}`}
          title="Open the file at these lines"
        >
          <Icon name="arrowRight" size={13} />
        </button>
      </div>
      {keyword && (citation.matched_terms ?? []).length > 0 && (
        <div
          className="source-terms"
          title="These words of the question appear in the excerpt"
        >
          {(citation.matched_terms ?? []).map((t) => (
            <span key={t} className="term">
              {t}
            </span>
          ))}
        </div>
      )}
      {active && (
        <div id={bodyId} className="source-body">
          <CodeView
            code={citation.snippet}
            language={language}
            startLine={citation.start_line}
            className="compact"
          />
          <div className="source-actions">
            <button type="button" className="btn btn-sm" onClick={onOpen}>
              <Icon name="file" size={13} /> Open in file
            </button>
            {citation.url && (
              <a
                className="btn btn-sm btn-ghost"
                href={citation.url}
                target="_blank"
                rel="noreferrer"
              >
                <Icon name="github" size={13} /> View on GitHub
              </a>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

/** A short file-type label from the extension: PY, TSX, MD... */
export function fileType(path: string): string {
  const name = path.split("/").pop() ?? path;
  if (/^dockerfile/i.test(name)) return "DOCKER";
  const dot = name.lastIndexOf(".");
  return dot > 0
    ? name
        .slice(dot + 1)
        .toUpperCase()
        .slice(0, 4)
    : "FILE";
}

const TYPE_TONE: Record<string, string> = {
  PY: "py",
  TS: "ts",
  TSX: "ts",
  JS: "js",
  JSX: "js",
  MJS: "js",
  CSS: "css",
  SCSS: "css",
  MD: "doc",
  RST: "doc",
  TXT: "doc",
  JSON: "cfg",
  YAML: "cfg",
  YML: "cfg",
  TOML: "cfg",
  INI: "cfg",
};

function FileBadge({ path }: { path: string }) {
  const type = fileType(path);
  return (
    <span
      className={`file-badge tone-${TYPE_TONE[type] ?? "other"}`}
      aria-hidden="true"
    >
      {type}
    </span>
  );
}

function Row({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="kv">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** Right-hand panel: what the selected answer was grounded in, and what the index contains. */
export function ContextPanel({
  repo,
  meta,
  answer,
  activeCitation,
  languageOf,
  onSelectCitation,
  onOpenFile,
  onClose,
}: Props) {
  const scores = (answer?.citations ?? [])
    .map((c) => c.score)
    .filter((s): s is number => s !== null);
  const allScored =
    !!answer &&
    answer.citations.length > 0 &&
    scores.length === answer.citations.length;
  const staleIndex =
    !!answer?.commitSha &&
    !!repo?.commit_sha &&
    answer.commitSha !== repo.commit_sha;

  // Sources can be folded away; a newly selected answer shows them again.
  const [sourcesOpen, setSourcesOpen] = useState(true);
  const answerId = answer?.id;
  useEffect(() => setSourcesOpen(true), [answerId]);

  return (
    <aside className="context" aria-label="Context">
      <header className="panel-head">
        <span className="panel-title">Context</span>
        <IconButton
          icon="close"
          label="Close context panel"
          shortcut="⌘."
          onClick={onClose}
          tooltipSide="left"
        />
      </header>

      <div className="context-scroll">
        <details
          className="context-section ctx-details ctx-sources"
          open={sourcesOpen}
          onToggle={(e) => setSourcesOpen(e.currentTarget.open)}
        >
          <summary>
            <Icon name="chevronRight" size={12} className="ctx-chevron" />
            Sources
            {answer && <span className="count">{answer.citations.length}</span>}
          </summary>
          {!answer ? (
            <p className="muted small">
              Sources for the selected answer appear here, with the exact lines
              that were retrieved.
            </p>
          ) : answer.citations.length === 0 ? (
            <p className="muted small">
              No excerpt matched the question closely enough, so the answer
              cites nothing.
            </p>
          ) : (
            <>
              {answer.retrievalNote && (
                <p className="notice-inline">{answer.retrievalNote}</p>
              )}
              <div className="sources">
                {answer.citations.map((c, i) => (
                  <SourceCard
                    key={`${c.path}:${c.start_line}`}
                    citation={c}
                    index={i}
                    active={activeCitation === i}
                    language={languageOf(c.path)}
                    onToggle={() =>
                      onSelectCitation(activeCitation === i ? null : i)
                    }
                    onOpen={() =>
                      onOpenFile(c.path, {
                        start: c.start_line,
                        end: c.end_line,
                      })
                    }
                  />
                ))}
              </div>
            </>
          )}
        </details>

        {answer && (
          <details className="context-section ctx-details">
            <summary>
              <Icon name="chevronRight" size={12} className="ctx-chevron" />
              Retrieval
              {answer.retrieval && (
                <RetrievalBadge
                  method={answer.retrieval}
                  note={answer.retrievalNote ?? null}
                />
              )}
            </summary>
            {allScored && (
              <ScoreChart
                scores={scores}
                threshold={meta?.min_relevance_score ?? null}
                active={activeCitation}
                onSelect={(i) => onSelectCitation(i)}
              />
            )}
            <dl className="kvs">
              <Row label="Question">
                <span className="clamp">{answer.question}</span>
              </Row>
              <Row label="Excerpts">
                {answer.citations.length}
                {meta && (
                  <span className="muted">of top {meta.retrieval_top_k}</span>
                )}
              </Row>
              {answer.ms !== undefined && (
                <Row label="Round trip">{(answer.ms / 1000).toFixed(2)}s</Row>
              )}
              {scores.length > 0 && (
                <Row label="Similarity">
                  <span className="mono">
                    {Math.max(...scores).toFixed(3)} –{" "}
                    {Math.min(...scores).toFixed(3)}
                  </span>
                </Row>
              )}
              <Row label="Commit">
                <span className="mono">
                  {answer.commitSha?.slice(0, 7) ?? "—"}
                </span>
                {staleIndex && (
                  <span className="tag tag-warn">re-indexed since</span>
                )}
              </Row>
            </dl>
          </details>
        )}

        {repo && (
          <details className="context-section ctx-details">
            <summary>
              <Icon name="chevronRight" size={12} className="ctx-chevron" />
              Index
              <span className="ctx-summary-meta mono">
                {repo.commit_sha?.slice(0, 7)}
              </span>
            </summary>
            <dl className="kvs">
              <Row label="Repository">
                <span className="mono">{repo.full_name}</span>
              </Row>
              <Row label="Commit">
                <span className="mono">
                  {repo.commit_sha?.slice(0, 7) ?? "—"}
                </span>
              </Row>
              <Row label="Files">{repo.file_count.toLocaleString()}</Row>
              <Row label="Chunks">{repo.chunk_count.toLocaleString()}</Row>
              <Row label="Indexed">{relativeTime(repo.indexed_at)}</Row>
              {meta && (
                <>
                  <Row label="Embedding">
                    <span className="mono">
                      {meta.embedding_model} · {meta.embedding_dimensions}d
                    </span>
                  </Row>
                  <Row label="Chat model">
                    <span className="mono">{meta.chat_model}</span>
                  </Row>
                  <Row label="Chunking">
                    <span className="mono">
                      {meta.chunk_lines} lines · {meta.chunk_overlap} overlap ·
                      ≤{meta.chunk_max_tokens} tok
                    </span>
                  </Row>
                </>
              )}
              <Row label="Symbols">
                <span className="muted">
                  Not extracted yet: retrieval works on code excerpts only.
                </span>
              </Row>
            </dl>
          </details>
        )}
      </div>
    </aside>
  );
}
