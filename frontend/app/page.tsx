"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, Citation, isActive, Job, Repository } from "../lib/api";

type Message = { role: "assistant" | "user"; text: string; citations?: Citation[] };
type Connection = "checking" | "ready" | "degraded" | "offline";

const POLL_MS = 1500;
const SUGGESTIONS = ["Explain the architecture", "Find authentication code", "How are errors handled?"];

function jobLabel(job: Job): string {
  switch (job.status) {
    case "queued":
      return "Queued…";
    case "cloning":
      return "Cloning repository…";
    case "parsing":
      return "Reading and chunking files…";
    case "embedding":
      return `Embedding ${job.chunks_embedded} / ${job.chunks_total} chunks…`;
    case "succeeded":
      return "Indexed";
    case "failed":
      return job.error ?? "Indexing failed";
  }
}

export default function Home() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const [connection, setConnection] = useState<Connection>("checking");

  const refresh = useCallback(async () => {
    const data = await api.listRepositories();
    setRepos(data);
    setSelectedId((current) => current ?? data[0]?.id ?? null);
    return data;
  }, []);

  useEffect(() => {
    api
      .readiness()
      .then((r) => setConnection(r.status === "ready" ? "ready" : "degraded"))
      .catch(() => setConnection("offline"));
    refresh().catch(() => setConnection("offline"));
  }, [refresh]);

  // Poll while any repository has an indexing job in progress.
  const anyActive = repos.some((r) => isActive(r.latest_job));
  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(() => void refresh().catch(() => undefined), POLL_MS);
    return () => clearInterval(timer);
  }, [anyActive, refresh]);

  const selected = repos.find((r) => r.id === selectedId) ?? null;

  async function indexRepository(e: FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      const { repository } = await api.indexRepository(url);
      setUrl("");
      setSelectedId(repository.id);
      setMessages([]);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setSubmitting(false);
    }
  }

  async function reindex(repo: Repository) {
    setError("");
    try {
      await api.reindex(repo.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    }
  }

  async function ask(e?: FormEvent) {
    e?.preventDefault();
    const q = question.trim();
    if (!q || !selected || selected.status !== "ready") return;
    setQuestion("");
    setMessages((m) => [...m, { role: "user", text: q }]);
    setAsking(true);
    setError("");
    try {
      const data = await api.ask(selected.id, q);
      setMessages((m) => [...m, { role: "assistant", text: data.answer, citations: data.citations }]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setAsking(false);
    }
  }

  const connectionLabel = {
    checking: "Checking API…",
    ready: "API connected",
    degraded: "Some services unavailable",
    offline: "API offline",
  }[connection];

  return (
    <main>
      <aside>
        <div className="brand">
          <span className="logo">CM</span>
          <div>
            <b>CodeMind</b>
            <small>CODEBASE INTELLIGENCE</small>
          </div>
        </div>
        <div className="side-label">WORKSPACE</div>
        <div className="nav active">⌘ &nbsp; Ask CodeMind</div>
        <div className="side-label repo-label">
          REPOSITORIES <span>{repos.length}</span>
        </div>
        {repos.map((r) => (
          <button
            className={`repo ${selectedId === r.id ? "chosen" : ""}`}
            key={r.id}
            onClick={() => {
              setSelectedId(r.id);
              setMessages([]);
            }}
          >
            <span className="repo-icon">◈</span>
            <span className="repo-name">{r.full_name}</span>
            <span className={`dot dot-${isActive(r.latest_job) ? "indexing" : r.status}`} title={r.status} />
          </button>
        ))}
        <div className="sidebar-bottom">
          <div className="avatar">D</div>
          <div>
            <b>Developer</b>
            <small>Local workspace</small>
          </div>
        </div>
      </aside>

      <section className="main">
        <header>
          <div>
            <div className="eyebrow">CODEBASE ASSISTANT</div>
            <h1>Understand your codebase.</h1>
            <p>Ask questions and get answers grounded in your source code.</p>
          </div>
          <div className={`status status-${connection}`}>
            <i /> {connectionLabel}
          </div>
        </header>

        <div className="workspace">
          <div className="repo-card">
            <div>
              <strong>Connect a repository</strong>
              <p>Index a public GitHub repository to start exploring.</p>
            </div>
            <form onSubmit={indexRepository}>
              <input
                required
                type="url"
                placeholder="https://github.com/owner/repository"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
              <button disabled={submitting}>{submitting ? "Queuing…" : "Index repository"}</button>
            </form>
          </div>

          {error && <div className="error">{error}</div>}

          {!selected ? (
            <div className="empty">
              <div className="empty-icon">⌘</div>
              <h2>Your code, with context.</h2>
              <p>Connect a public repository above, then ask about its architecture, files, or behavior.</p>
            </div>
          ) : (
            <div className="chat">
              <div className="repo-context">
                <span>◈</span>
                <b>{selected.full_name}</b>
                {selected.commit_sha && <code className="sha">{selected.commit_sha.slice(0, 7)}</code>}
                <span className={`indexed state-${isActive(selected.latest_job) ? "indexing" : selected.status}`}>
                  {selected.latest_job ? jobLabel(selected.latest_job) : selected.status}
                </span>
              </div>

              {isActive(selected.latest_job) && selected.latest_job && (
                <div className="progress">
                  <div
                    className="progress-bar"
                    style={{
                      width: `${
                        selected.latest_job.chunks_total
                          ? Math.round((100 * selected.latest_job.chunks_embedded) / selected.latest_job.chunks_total)
                          : 5
                      }%`,
                    }}
                  />
                </div>
              )}

              {selected.status === "failed" && !isActive(selected.latest_job) && (
                <div className="empty compact">
                  <h2>Indexing failed</h2>
                  <p>{selected.latest_job?.error ?? "Unknown error."}</p>
                  <div className="suggestions">
                    <button onClick={() => void reindex(selected)}>Retry indexing ↻</button>
                  </div>
                </div>
              )}

              {selected.status === "ready" && messages.length === 0 && (
                <div className="empty compact">
                  <div className="empty-icon">✳</div>
                  <h2>Ask about this repository</h2>
                  <p>
                    {selected.file_count} files · {selected.chunk_count} chunks indexed. Answers cite files and line
                    ranges from the indexed commit.
                  </p>
                  <div className="suggestions">
                    {SUGGESTIONS.map((s) => (
                      <button key={s} onClick={() => setQuestion(s)}>
                        {s} ↗
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {messages.map((m, i) => (
                <article className={`message ${m.role}`} key={i}>
                  <div className="message-label">{m.role === "assistant" ? "✳ CodeMind" : "YOU"}</div>
                  <div className="message-text">{m.text}</div>
                  {m.citations?.map((c, j) => (
                    <details className="citation" key={j}>
                      <summary>
                        <code>{c.path}</code>
                        <span>
                          Lines {c.start_line}–{c.end_line}
                          {c.url && (
                            <>
                              {" · "}
                              <a href={c.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
                                GitHub ↗
                              </a>
                            </>
                          )}
                        </span>
                      </summary>
                      <pre>{c.snippet}</pre>
                    </details>
                  ))}
                </article>
              ))}
              {asking && (
                <article className="message assistant">
                  <div className="message-label">✳ CodeMind</div>
                  <div className="message-text thinking">Searching the repository…</div>
                </article>
              )}

              <form className="ask" onSubmit={(e) => void ask(e)}>
                <textarea
                  placeholder={
                    selected.status === "ready"
                      ? "Ask a question about your codebase…"
                      : "Available once indexing finishes"
                  }
                  disabled={selected.status !== "ready"}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void ask();
                    }
                  }}
                />
                <div>
                  <small>Answers use retrieved source code and include citations.</small>
                  <button
                    disabled={asking || !question.trim() || selected.status !== "ready"}
                    aria-label="Send question"
                  >
                    ↑
                  </button>
                </div>
              </form>
            </div>
          )}
        </div>
      </section>
    </main>
  );
}
