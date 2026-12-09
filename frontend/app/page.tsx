"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Composer } from "../components/Composer";
import { ContextPanel } from "../components/ContextPanel";
import { FileView } from "../components/FileView";
import { Icon } from "../components/Icon";
import { OverviewView } from "../components/OverviewView";
import { SettingsView } from "../components/SettingsView";
import { Sidebar, type View } from "../components/Sidebar";
import { messageAnchor, Thread } from "../components/Thread";
import { TopBar } from "../components/TopBar";
import { useConversations, type Message } from "../hooks/useConversations";
import { useReadiness } from "../hooks/useReadiness";
import { useRepoFiles } from "../hooks/useRepoFiles";
import { useRepositories } from "../hooks/useRepositories";
import { api, type Repository } from "../lib/api";
import { displayState, jobLabel } from "../lib/format";
import { suggestQuestions } from "../lib/tree";

const SELECTED_KEY = "codemind.selectedRepo";
const WIDE_QUERY = "(min-width: 1280px)";

type Range = { start: number; end: number };
type Answer = Extract<Message, { role: "assistant" }>;
type Question = Extract<Message, { role: "user" }>;

export default function Home() {
  const { repos, loaded, loadError, refresh } = useRepositories();
  const connection = useReadiness();
  const conversations = useConversations();

  const [chosenId, setChosenId] = useState<string | null>(null);
  const [view, setView] = useState<View>("workspace");
  const [openFile, setOpenFile] = useState<{ path: string; range: Range | null } | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [focus, setFocus] = useState<{ messageId: string; citation: number | null } | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [actionError, setActionError] = useState<string | null>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  // Restore the last repository, and open the context panel by default on wide screens.
  useEffect(() => {
    setChosenId(window.localStorage.getItem(SELECTED_KEY));
    setPanelOpen(window.matchMedia?.(WIDE_QUERY).matches ?? false);
  }, []);

  const selected: Repository | null = repos.find((r) => r.id === chosenId) ?? repos[0] ?? null;
  const repoId = selected?.id ?? null;
  const files = useRepoFiles(repoId, selected?.indexed_at ?? null);
  const conversation = conversations.get(repoId);
  const draft = repoId ? (drafts[repoId] ?? "") : "";
  const ready = selected?.status === "ready";

  const answers = conversation.messages.filter((m): m is Answer => m.role === "assistant");
  const focusedAnswer =
    answers.find((m) => m.id === focus?.messageId) ?? (answers.length ? answers[answers.length - 1] : null);
  const activeCitation = focusedAnswer && focus?.messageId === focusedAnswer.id ? focus.citation : null;
  const questions = conversation.messages.filter((m): m is Question => m.role === "user").slice(-8).reverse();

  const languageByPath = useMemo(() => {
    const map = new Map<string, string>();
    if (files.status === "loaded") for (const f of files.files) map.set(f.path, f.language);
    return map;
  }, [files]);
  const suggestions = useMemo(() => suggestQuestions(files.status === "loaded" ? files.files : []), [files]);

  const selectRepo = useCallback((id: string) => {
    setChosenId(id);
    window.localStorage.setItem(SELECTED_KEY, id);
    setFocus(null);
    setOpenFile(null);
    setView((v) => (v === "file" ? "workspace" : v));
    setSidebarOpen(false);
  }, []);

  const navigate = (next: Exclude<View, "file">) => {
    setView(next);
    setSidebarOpen(false);
  };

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
      selectRepo(repository.id);
      setView("overview");
    });

  function deleteRepo(repo: Repository) {
    if (!window.confirm(`Delete ${repo.full_name} and its index? This cannot be undone.`)) return;
    void run(async () => {
      await api.deleteRepository(repo.id);
      conversations.clear(repo.id);
      if (repo.id === repoId) {
        setChosenId(null);
        window.localStorage.removeItem(SELECTED_KEY);
      }
    });
  }

  function send(question: string) {
    if (!repoId) return;
    setDrafts((d) => ({ ...d, [repoId]: "" }));
    setFocus(null);
    void conversations.ask(repoId, question);
  }

  function prefill(question: string) {
    if (!repoId) return;
    setDrafts((d) => ({ ...d, [repoId]: question }));
    setView("workspace");
    requestAnimationFrame(() => composerRef.current?.focus());
  }

  function openPath(path: string, range: Range | null = null) {
    setOpenFile({ path, range });
    setView("file");
    setSidebarOpen(false);
  }

  function cite(messageId: string, index: number) {
    setFocus({ messageId, citation: index });
    setPanelOpen(true);
  }

  function jumpToMessage(id: string) {
    setView("workspace");
    setSidebarOpen(false);
    requestAnimationFrame(() => {
      const el = document.getElementById(messageAnchor(id));
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
      el?.classList.remove("flash");
      void el?.offsetWidth;
      el?.classList.add("flash");
    });
  }

  // Global shortcuts: "/" focuses the composer, ⌘K switches repository, ⌘. toggles the panel.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea, [contenteditable]");
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSidebarOpen(true);
        setSwitcherOpen((open) => !open);
      } else if (mod && e.key === ".") {
        e.preventDefault();
        setPanelOpen((open) => !open);
      } else if (e.key === "/" && !typing && !mod) {
        e.preventDefault();
        setView("workspace");
        requestAnimationFrame(() => composerRef.current?.focus());
      } else if (e.key === "Escape") {
        setSidebarOpen(false);
        if (!window.matchMedia?.(WIDE_QUERY).matches) setPanelOpen(false);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const titles: Record<View, string> = {
    overview: "Overview",
    workspace: "AI Workspace",
    file: openFile?.path.split("/").pop() ?? "File",
    settings: "Settings",
  };
  const state = selected ? displayState(selected) : null;
  const error = actionError ?? loadError;

  return (
    <div className={`app ${panelOpen ? "panel-open" : ""} ${sidebarOpen ? "sidebar-open" : ""}`}>
      <Sidebar
        repos={repos}
        loaded={loaded}
        selected={selected}
        onSelectRepo={selectRepo}
        onIndex={indexRepository}
        switcherOpen={switcherOpen}
        setSwitcherOpen={setSwitcherOpen}
        view={view}
        onNavigate={navigate}
        files={files}
        openPath={openFile?.path ?? null}
        onOpenFile={(path) => openPath(path)}
        questions={questions}
        onJumpToMessage={jumpToMessage}
      />
      <button type="button" className="scrim sidebar-scrim" aria-label="Close sidebar" tabIndex={-1} onClick={() => setSidebarOpen(false)} />

      <main className="main">
        <TopBar
          repo={selected}
          title={titles[view]}
          subtitle={view === "file" && openFile?.range ? `:${openFile.range.start}-${openFile.range.end}` : undefined}
          connection={connection}
          panelOpen={panelOpen}
          onTogglePanel={() => setPanelOpen((o) => !o)}
          onOpenSidebar={() => setSidebarOpen(true)}
        />

        {error && (
          <div className="banner" role="alert">
            <Icon name="alert" size={15} />
            <span>{error}</span>
            {actionError && (
              <button type="button" className="icon-btn" aria-label="Dismiss" onClick={() => setActionError(null)}>
                <Icon name="close" size={14} />
              </button>
            )}
          </div>
        )}

        {view === "overview" && (
          <OverviewView
            repo={selected}
            loaded={loaded}
            files={files}
            onIndex={indexRepository}
            onReindex={() => selected && void run(() => api.reindex(selected.id))}
            onDelete={() => selected && deleteRepo(selected)}
            onOpenFile={(p) => openPath(p)}
            onAsk={() => {
              setView("workspace");
              requestAnimationFrame(() => composerRef.current?.focus());
            }}
          />
        )}

        {view === "settings" && (
          <SettingsView
            connection={connection}
            repos={repos}
            onDelete={deleteRepo}
            onClearConversations={() => {
              if (window.confirm("Clear every conversation stored in this browser?")) conversations.clearAll();
            }}
          />
        )}

        {view === "file" && selected && openFile && (
          <FileView repoId={selected.id} path={openFile.path} range={openFile.range} onAsk={prefill} />
        )}

        {view === "workspace" &&
          (!selected ? (
            <OverviewView
              repo={null}
              loaded={loaded}
              files={files}
              onIndex={indexRepository}
              onReindex={() => undefined}
              onDelete={() => undefined}
              onOpenFile={() => undefined}
              onAsk={() => undefined}
            />
          ) : (
            <section className="view workspace" aria-label={`Conversation about ${selected.full_name}`}>
              <div className="workspace-scroll">
                {conversation.messages.length === 0 && !conversation.pending ? (
                  <div className="ws-empty">
                    <span className="brand-mark large" aria-hidden="true">
                      <Icon name="logo" size={20} />
                    </span>
                    <h2>Ask about {selected.name}</h2>
                    {ready ? (
                      <>
                        <p className="muted">
                          Answers are grounded in {selected.chunk_count.toLocaleString()} indexed chunks from{" "}
                          {selected.file_count.toLocaleString()} files and cite the lines they use.
                        </p>
                        <div className="suggestions" aria-label="Suggested questions">
                          {suggestions.map((s) => (
                            <button type="button" key={s} className="suggestion" onClick={() => send(s)}>
                              <Icon name="sparkle" size={13} />
                              <span>{s}</span>
                            </button>
                          ))}
                        </div>
                      </>
                    ) : (
                      <p className="muted">
                        {state === "failed"
                          ? "Indexing failed. Open the overview to see why and re-index."
                          : selected.latest_job
                            ? `${jobLabel(selected.latest_job)}… Questions open once indexing finishes.`
                            : "Questions open once indexing finishes."}
                      </p>
                    )}
                  </div>
                ) : (
                  <Thread
                    messages={conversation.messages}
                    pending={conversation.pending}
                    activeMessageId={panelOpen ? (focusedAnswer?.id ?? null) : null}
                    activeCitation={activeCitation}
                    onCite={cite}
                    onShowSources={(id) => {
                      setFocus({ messageId: id, citation: null });
                      setPanelOpen(true);
                    }}
                    onRetry={(id) => void conversations.retry(selected.id, id)}
                  />
                )}
              </div>
              <div className="composer-wrap">
                <Composer
                  inputRef={composerRef}
                  value={draft}
                  onChange={(value) => setDrafts((d) => ({ ...d, [selected.id]: value }))}
                  onSubmit={() => send(draft)}
                  disabled={!ready}
                  pending={conversation.pending}
                  placeholder={ready ? `Ask about ${selected.full_name}…` : "Available once indexing finishes"}
                  context={
                    ready && selected.commit_sha
                      ? `${selected.full_name} @ ${selected.commit_sha.slice(0, 7)}`
                      : undefined
                  }
                />
                {conversation.messages.length > 0 && (
                  <button type="button" className="link-btn" onClick={() => conversations.clear(selected.id)}>
                    Clear conversation
                  </button>
                )}
              </div>
            </section>
          ))}
      </main>

      {panelOpen && (
        <>
          <button type="button" className="scrim panel-scrim" aria-label="Close context panel" tabIndex={-1} onClick={() => setPanelOpen(false)} />
          <ContextPanel
            repo={selected}
            answer={focusedAnswer}
            activeCitation={activeCitation}
            languageOf={(p) => languageByPath.get(p)}
            onSelectCitation={(i) => focusedAnswer && setFocus({ messageId: focusedAnswer.id, citation: i })}
            onOpenFile={(p, range) => openPath(p, range ?? null)}
            onClose={() => setPanelOpen(false)}
          />
        </>
      )}
    </div>
  );
}
