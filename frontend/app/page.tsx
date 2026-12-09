"use client";

import { useState } from "react";
import { Composer } from "../components/Composer";
import { ConnectRepoForm } from "../components/ConnectRepoForm";
import { RepoHeader } from "../components/RepoHeader";
import { Sidebar } from "../components/Sidebar";
import { StatusPill } from "../components/StatusPill";
import { Thread } from "../components/Thread";
import { useConversations } from "../hooks/useConversations";
import { useReadiness } from "../hooks/useReadiness";
import { useRepositories } from "../hooks/useRepositories";
import { api } from "../lib/api";

const SUGGESTIONS = [
  "Explain the architecture of this project",
  "Where is authentication implemented?",
  "How are errors handled?",
];

export default function Home() {
  const { repos, loaded, loadError, refresh } = useRepositories();
  const connection = useReadiness();
  const conversations = useConversations();
  const [chosenId, setChosenId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [actionError, setActionError] = useState<string | null>(null);

  // Fall back to the first repository when nothing (or a deleted one) is selected.
  const selected = repos.find((r) => r.id === chosenId) ?? repos[0] ?? null;
  const conversation = conversations.get(selected?.id ?? null);
  const draft = selected ? (drafts[selected.id] ?? "") : "";
  const setDraft = (value: string) => selected && setDrafts((d) => ({ ...d, [selected.id]: value }));

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setActionError(null);
    try {
      await action();
      await refresh();
      return true;
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Request failed");
      return false;
    }
  }

  const indexRepository = (url: string) =>
    run(async () => {
      const { repository } = await api.indexRepository(url);
      setChosenId(repository.id);
    });

  function deleteSelected() {
    if (!selected) return;
    if (!window.confirm(`Delete ${selected.full_name} and its index? This cannot be undone.`)) return;
    const id = selected.id;
    void run(async () => {
      await api.deleteRepository(id);
      conversations.clear(id);
      setChosenId(null);
    });
  }

  function send(question: string) {
    if (!selected) return;
    const id = selected.id;
    setDrafts((d) => ({ ...d, [id]: "" }));
    void conversations.ask(id, question);
  }

  const ready = selected?.status === "ready";

  return (
    <div className="app">
      <Sidebar repos={repos} loaded={loaded} selectedId={selected?.id ?? null} onSelect={setChosenId} />

      <main className="main">
        <header className="topbar">
          <div>
            <h1>Understand your codebase</h1>
            <p>Answers grounded in your source code, with line-level citations.</p>
          </div>
          <StatusPill connection={connection} />
        </header>

        <div className="workspace">
          <ConnectRepoForm onSubmit={indexRepository} compact={repos.length > 0} />

          {(actionError ?? loadError) && (
            <div className="notice error" role="alert">
              {actionError ?? loadError}
              {actionError && (
                <button type="button" className="notice-close" aria-label="Dismiss" onClick={() => setActionError(null)}>
                  ×
                </button>
              )}
            </div>
          )}

          {!selected ? (
            loaded && (
              <div className="empty">
                <div className="empty-icon" aria-hidden="true">
                  ⌘
                </div>
                <h2>Your code, with context.</h2>
                <p>
                  Index a public repository above. CodeMind reads it at a fixed commit, then answers questions about
                  its architecture, files and behaviour, and cites the lines it used.
                </p>
              </div>
            )
          ) : (
            <section className="chat" aria-label={`Chat about ${selected.full_name}`}>
              <RepoHeader
                repo={selected}
                onReindex={() => void run(() => api.reindex(selected.id))}
                onDelete={deleteSelected}
                onClearChat={conversation.messages.length ? () => conversations.clear(selected.id) : null}
              />

              {ready && conversation.messages.length === 0 && !conversation.pending && (
                <div className="empty compact">
                  <h2>Ask about {selected.name}</h2>
                  <p>Answers cite files and line ranges from the indexed commit.</p>
                  <div className="suggestions">
                    {SUGGESTIONS.map((s) => (
                      <button type="button" key={s} onClick={() => send(s)}>
                        {s}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <Thread messages={conversation.messages} pending={conversation.pending} />

              <Composer
                value={draft}
                onChange={setDraft}
                onSubmit={() => send(draft)}
                disabled={!ready}
                pending={conversation.pending}
                placeholder={ready ? `Ask about ${selected.full_name}…` : "Available once indexing finishes"}
              />
            </section>
          )}
        </div>
      </main>
    </div>
  );
}
