"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CommandPalette,
  type PaletteAction,
} from "../components/CommandPalette";
import { ContextPanel } from "../components/ContextPanel";
import {
  PaneResizer,
  useStoredWidth,
  type PaneLimits,
} from "../components/PaneResizer";
import { FileView } from "../components/FileView";
import { Icon } from "../components/Icon";
import { ArchitectureView } from "../components/ArchitectureView";
import { ChangeRiskView } from "../components/ChangeRiskView";
import { ImpactView, type ImpactMode } from "../components/ImpactView";
import { OverviewView } from "../components/OverviewView";
import { GitHubAccess } from "../components/GitHubAccess";
import { SettingsView } from "../components/SettingsView";
import { StatusBar } from "../components/StatusBar";
import { INVESTIGATE_VIEWS, Sidebar, type View } from "../components/Sidebar";
import { InvestigateBox } from "../components/InvestigateBox";
import { InvestigateTabs } from "../components/InvestigateTabs";
import { SnapshotsView } from "../components/SnapshotsView";
import { messageAnchor } from "../components/Thread";
import {
  useExampleQuestions,
  WorkspaceView,
} from "../components/WorkspaceView";
import { TopBar } from "../components/TopBar";
import { conversationOwner, useConversations, type Message } from "../hooks/useConversations";
import { useMeta } from "../hooks/useMeta";
import { useReadiness } from "../hooks/useReadiness";
import { useRepoFiles } from "../hooks/useRepoFiles";
import { useRepositories } from "../hooks/useRepositories";
import { SessionContext, useSession } from "../hooks/useSession";
import { api, type Repository } from "../lib/api";
import { canAsk, displayState } from "../lib/format";
import { classifyInvestigation, exactMatch, type InvestigateMode } from "../lib/intent";

const SELECTED_KEY = "codemind.selectedRepo";
const WIDE_QUERY = "(min-width: 1280px)";
const COLLAPSED_KEY = "codemind.sidebarCollapsed";
const SIDEBAR_LIMITS: PaneLimits = { min: 200, max: 440, initial: 248 };
const PANEL_LIMITS: PaneLimits = { min: 300, max: 720, initial: 380 };
/** The workspace column never gets narrower than this while a pane is dragged. */
const MIN_CENTRE = 480;
/** Below this width the context panel floats over the workspace instead of taking a column. */
const PANEL_DOCKED_MIN = 1280;

type Range = { start: number; end: number };
type Answer = Extract<Message, { role: "assistant" }>;
type Question = Extract<Message, { role: "user" }>;

export default function Home() {
  const { repos, loaded, loadError, refresh } = useRepositories();
  const connection = useReadiness();
  const meta = useMeta();
  const session = useSession();
  const conversations = useConversations(conversationOwner(session.me));

  const [chosenId, setChosenId] = useState<string | null>(null);
  const [view, setView] = useState<View>("overview");
  const [openFile, setOpenFile] = useState<{
    path: string;
    range: Range | null;
  } | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false); // the drawer on small screens
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false); // hidden on large screens
  const [sidebarWidth, setSidebarWidth] = useStoredWidth(
    "codemind.sidebarWidth",
    SIDEBAR_LIMITS,
  );
  const [panelWidth, setPanelWidth] = useStoredWidth(
    "codemind.panelWidth",
    PANEL_LIMITS,
  );
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [tabs, setTabs] = useState<string[]>([]);
  const [focus, setFocus] = useState<{
    messageId: string;
    citation: number | null;
  } | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [archModule, setArchModule] = useState<string | null>(null);
  const [impactTarget, setImpactTarget] = useState<string | null>(null);
  const [impactMode, setImpactMode] = useState<ImpactMode>("impact");
  // Sent from the investigation input: a name to search for, or a pull request to analyse.
  const [impactQuery, setImpactQuery] = useState<{ text: string; seq: number } | null>(null);
  const [changeRequest, setChangeRequest] = useState<{ input: string; seq: number } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  // Coming back from GitHub with a sign-in problem: show it once, then tidy the address bar.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const problem = params.get("auth_error");
    if (problem) {
      setActionError(problem);
      window.history.replaceState(null, "", window.location.pathname);
    }
    // Coming back from creating, installing or connecting the GitHub App: open its panel.
    const app = params.get("github_app");
    if (app) {
      if (app === "error") {
        setActionError(params.get("github_app_error") ?? "Connecting GitHub failed.");
      } else if (app === "none") {
        setActionError(
          "GitHub reported no installation of the App for your account. Install it on GitHub first.",
        );
      }
      setView("settings");
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, []);

  // Restore the last repository, and open the context panel by default on wide screens.
  useEffect(() => {
    setChosenId(window.localStorage.getItem(SELECTED_KEY));
    setSidebarCollapsed(window.localStorage.getItem(COLLAPSED_KEY) === "1");
    setPanelOpen(window.matchMedia?.(WIDE_QUERY).matches ?? false);
  }, []);

  const selected: Repository | null =
    repos.find((r) => r.id === chosenId) ?? repos[0] ?? null;
  const repoId = selected?.id ?? null;
  const files = useRepoFiles(repoId, selected?.indexed_at ?? null);
  const conversation = conversations.get(repoId);
  const draft = repoId ? (drafts[repoId] ?? "") : "";
  const ready = canAsk(selected);

  const answers = conversation.messages.filter(
    (m): m is Answer => m.role === "assistant",
  );
  const focusedAnswer =
    answers.find((m) => m.id === focus?.messageId) ??
    (answers.length ? answers[answers.length - 1] : null);
  const activeCitation =
    focusedAnswer && focus?.messageId === focusedAnswer.id
      ? focus.citation
      : null;
  const questions = conversation.messages
    .filter((m): m is Question => m.role === "user")
    .slice(-8)
    .reverse();

  const languageByPath = useMemo(() => {
    const map = new Map<string, string>();
    if (files.status === "loaded")
      for (const f of files.files) map.set(f.path, f.language);
    return map;
  }, [files]);
  const suggestions = useExampleQuestions(files).map((q) => q.text);

  const selectRepo = useCallback((id: string) => {
    setChosenId(id);
    window.localStorage.setItem(SELECTED_KEY, id);
    setFocus(null);
    setOpenFile(null);
    setTabs([]);
    setArchModule(null);
    setImpactTarget(null);
    setImpactQuery(null);
    setChangeRequest(null);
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
    if (
      !window.confirm(
        `Delete ${repo.full_name} and its index? This cannot be undone.`,
      )
    )
      return;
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
    // Refresh the allowance shown in the sidebar once the API has counted the question.
    void conversations.ask(repoId, question).then(() => session.refresh());
  }

  async function signOut() {
    await run(async () => {
      await session.logout();
      setChosenId(null);
      window.localStorage.removeItem(SELECTED_KEY);
    });
  }

  function prefill(question: string) {
    if (!repoId) return;
    if (question) setDrafts((d) => ({ ...d, [repoId]: question }));
    setView("workspace");
    requestAnimationFrame(() => composerRef.current?.focus());
  }

  /**
   * The investigation input: decide which capability answers it and open it there. Returns a
   * message to show under the input when nothing could be started.
   */
  async function investigate(text: string, mode: InvestigateMode): Promise<string | null> {
    if (!selected) return "Choose a repository first.";
    const paths = new Set(files.status === "loaded" ? files.files.map((f) => f.path) : []);
    const intent = classifyInvestigation(text, mode, { repoFullName: selected.full_name, paths });
    const askQuestion = (question: string) => {
      if (selected.answers_available === false) {
        return "Answers from the AI model are off for this private repository while the model is hosted. Name a function, file or route to see what depends on it, or review a pull request.";
      }
      setView("workspace");
      send(question);
      return null;
    };
    const openGraph = (key: string, graphMode: ImpactMode) => {
      setImpactTarget(key);
      setImpactMode(graphMode);
      setImpactQuery(null);
      setView("impact");
    };
    switch (intent.kind) {
      case "invalid":
        return intent.message;
      case "question":
        return askQuestion(intent.text);
      case "change":
        setChangeRequest({ input: intent.input, seq: Date.now() });
        setView("changes");
        return null;
      case "target":
        openGraph(intent.key, intent.mode);
        return null;
      case "lookup": {
        let nodes: Awaited<ReturnType<typeof api.searchCode>> = [];
        try {
          nodes = await api.searchCode(selected.id, intent.query);
        } catch {
          nodes = []; // no graph for this snapshot yet: fall through
        }
        const match = exactMatch(nodes, intent.query);
        if (match) {
          openGraph(match.key, intent.mode);
          return null;
        }
        if (intent.fallbackToQuestion) return askQuestion(text.trim());
        // Several candidates, or none exactly: let the developer pick, never guess.
        setImpactTarget(null);
        setImpactMode(intent.mode);
        setImpactQuery({ text: intent.query, seq: Date.now() });
        setView("impact");
        return null;
      }
    }
  }

  function openPath(path: string, range: Range | null = null) {
    setOpenFile({ path, range });
    setTabs((t) => (t.includes(path) ? t : [...t, path].slice(-8)));
    setView("file");
    setSidebarOpen(false);
  }

  function closeTab(path: string) {
    setTabs((current) => {
      const next = current.filter((p) => p !== path);
      if (openFile?.path === path) {
        const fallback = next[next.length - 1];
        if (fallback) setOpenFile({ path: fallback, range: null });
        else {
          setOpenFile(null);
          setView("workspace");
        }
      }
      return next;
    });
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

  // Keys 1–6 ask an example question from the empty workspace (when not typing).
  const quickAsk = useRef<((n: number) => boolean) | null>(null);
  quickAsk.current = (n: number) => {
    const question = suggestions[n - 1];
    if (
      view !== "workspace" ||
      !ready ||
      conversation.messages.length ||
      conversation.pending ||
      !question
    )
      return false;
    send(question);
    return true;
  };

  function toggleSidebar() {
    if (!window.matchMedia?.("(min-width: 860px)").matches) {
      setSidebarOpen((open) => !open);
      return;
    }
    setSidebarCollapsed((collapsed) => {
      window.localStorage.setItem(COLLAPSED_KEY, collapsed ? "0" : "1");
      return !collapsed;
    });
  }
  const toggleSidebarRef = useRef(toggleSidebar);
  toggleSidebarRef.current = toggleSidebar;

  // Global shortcuts: "/" focuses the composer, ⌘K switches repository, ⌘. toggles the panel.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const typing =
        e.target instanceof HTMLElement &&
        e.target.closest("input, textarea, [contenteditable]");
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSwitcherOpen(false);
        setPaletteOpen((open) => !open);
      } else if (mod && e.key.toLowerCase() === "b") {
        e.preventDefault();
        toggleSidebarRef.current();
      } else if (mod && e.key === ".") {
        e.preventDefault();
        setPanelOpen((open) => !open);
      } else if (e.key === "/" && !typing && !mod) {
        e.preventDefault();
        setView("workspace");
        requestAnimationFrame(() => composerRef.current?.focus());
      } else if (
        !typing &&
        !mod &&
        /^[1-6]$/.test(e.key) &&
        quickAsk.current?.(Number(e.key))
      ) {
        e.preventDefault();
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
    architecture: "Architecture",
    workspace: "Investigate",
    impact: "Investigate",
    history: "Snapshots and history",
    changes: "Change Risk",
    file: openFile?.path.split("/").pop() ?? "File",
    settings: "Settings",
  };
  const state = selected ? displayState(selected) : null;
  const lastLatencyMs =
    [...answers].reverse().find((a) => a.ms !== undefined)?.ms ?? null;
  const fileList = files.status === "loaded" ? files.files : [];

  const paletteActions: PaletteAction[] = [
    {
      id: "ask",
      label: "Ask a question",
      icon: "chat",
      shortcut: "/",
      run: () => prefill(""),
      disabled: !ready,
    },
    {
      id: "overview",
      label: "Go to overview",
      icon: "overview",
      run: () => navigate("overview"),
    },
    {
      id: "workspace",
      label: "Investigate",
      icon: "search",
      run: () => navigate("workspace"),
    },
    {
      id: "impact",
      label: "Find what depends on a function, file or route",
      icon: "impact",
      run: () => {
        setImpactMode("impact");
        navigate("impact");
      },
    },
    {
      id: "history",
      label: "Snapshots and history",
      icon: "history",
      run: () => navigate("history"),
    },
    {
      id: "changes",
      label: "Analyse a pull request",
      icon: "shield",
      run: () => navigate("changes"),
    },
    {
      id: "settings",
      label: "Open settings",
      icon: "settings",
      run: () => navigate("settings"),
    },
    {
      id: "sidebar",
      label: sidebarCollapsed ? "Show sidebar" : "Hide sidebar",
      icon: "sidebar",
      shortcut: "⌘B",
      run: toggleSidebar,
    },
    {
      id: "panel",
      label: panelOpen ? "Hide context panel" : "Show context panel",
      icon: "panel",
      shortcut: "⌘.",
      run: () => setPanelOpen((o) => !o),
    },
    {
      id: "add",
      label: "Index a new repository",
      icon: "plus",
      run: () => {
        setSidebarOpen(true);
        setSwitcherOpen(true);
      },
    },
    {
      id: "reindex",
      label: "Re-index current repository",
      icon: "refresh",
      run: () => selected && void run(() => api.reindex(selected.id)),
      disabled: !selected || state === "indexing",
    },
    {
      id: "clear",
      label: "Clear this conversation",
      icon: "trash",
      run: () => repoId && conversations.clear(repoId),
      disabled: !conversation.messages.length,
    },
  ];
  const error = actionError ?? loadError;

  const sidebarReserve = () =>
    MIN_CENTRE +
    (panelOpen && window.innerWidth >= PANEL_DOCKED_MIN ? panelWidth : 0);
  const panelReserve = () => MIN_CENTRE + (sidebarCollapsed ? 0 : sidebarWidth);

  return (
    <SessionContext.Provider value={session.me}>
      <div
        className={`app ${panelOpen ? "panel-open" : ""} ${sidebarOpen ? "sidebar-open" : ""} ${sidebarCollapsed ? "side-collapsed" : ""}`}
        style={{
          ["--side-w" as string]: `${sidebarWidth}px`,
          ["--panel-w" as string]: `${panelWidth}px`,
        }}
      >
        {!sidebarCollapsed && (
          <PaneResizer
            side="left"
            label="Resize sidebar"
            width={sidebarWidth}
            limits={SIDEBAR_LIMITS}
            reserved={sidebarReserve}
            onChange={setSidebarWidth}
          />
        )}
        <Sidebar
          repos={repos}
          loaded={loaded}
          selected={selected}
          onSelectRepo={selectRepo}
          onIndex={indexRepository}
          onOpenPrivate={() => navigate("settings")}
          switcherOpen={switcherOpen}
          setSwitcherOpen={setSwitcherOpen}
          view={view}
          onNavigate={navigate}
          files={files}
          openPath={openFile?.path ?? null}
          onOpenFile={(path) => openPath(path)}
          questions={questions}
          onJumpToMessage={jumpToMessage}
          me={session.me}
          onLogout={() => void signOut()}
        />
        <button
          type="button"
          className="scrim sidebar-scrim"
          aria-label="Close sidebar"
          tabIndex={-1}
          onClick={() => setSidebarOpen(false)}
        />

        <main className="main">
          <TopBar
            repo={selected}
            title={titles[view]}
            subtitle={
              view === "file" && openFile?.range
                ? `:${openFile.range.start}-${openFile.range.end}`
                : undefined
            }
            connection={connection}
            panelOpen={panelOpen}
            onTogglePanel={() => setPanelOpen((o) => !o)}
            onOpenSidebar={() => setSidebarOpen(true)}
            sidebarCollapsed={sidebarCollapsed}
            onToggleSidebar={toggleSidebar}
          />

          {error && (
            <div className="banner" role="alert">
              <Icon name="alert" size={15} />
              <span>{error}</span>
              {actionError && (
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Dismiss"
                  onClick={() => setActionError(null)}
                >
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
              onReindex={() =>
                selected && void run(() => api.reindex(selected.id))
              }
              onDelete={() => selected && deleteRepo(selected)}
              onOpenFile={(p) => openPath(p)}
              onAsk={() => {
                setView("workspace");
                requestAnimationFrame(() => composerRef.current?.focus());
              }}
              onOpenModule={(m) => {
                setArchModule(m || null);
                setView("architecture");
              }}
              onOpenImpact={(path) => {
                setImpactTarget(`file:${path}`);
                setImpactMode("impact");
                setImpactQuery(null);
                setView("impact");
              }}
              onGraphAction={(action) => {
                if (action === "architecture") setView("architecture");
                else if (action === "changes") setView("changes");
                else {
                  setImpactMode(action);
                  setView("impact");
                }
              }}
              investigate={
                selected && (
                  <InvestigateBox
                    key={selected.id}
                    repoName={selected.full_name}
                    commitSha={selected.commit_sha}
                    ready={ready}
                    notReadyReason={
                      state === "failed" ? "Indexing failed: re-index to investigate" : "Available once indexed"
                    }
                    onSubmit={investigate}
                  />
                )
              }
            />
          )}

          {(view === "architecture" || view === "impact" || view === "changes" || view === "history") && !selected && (
            <OverviewView
              repo={null}
              loaded={loaded}
              files={files}
              onIndex={indexRepository}
              onReindex={() => undefined}
              onDelete={() => undefined}
              onOpenFile={() => undefined}
              onAsk={() => undefined}
              onOpenModule={() => undefined}
            />
          )}

          {view === "architecture" && selected && (
            <ArchitectureView
              repo={selected}
              files={files}
              module={archModule}
              onSelectModule={setArchModule}
              onOpenFile={(p, line) => openPath(p, line ? { start: line, end: line } : null)}
              onAsk={prefill}
              onImpact={(key, mode) => {
                setImpactTarget(key);
                setImpactMode(mode ?? "impact");
                setView("impact");
              }}
            />
          )}

          {INVESTIGATE_VIEWS.includes(view) && selected && (
            <InvestigateTabs
              active={view === "workspace" ? "ask" : impactMode}
              onChange={(tab) => {
                if (tab === "ask") setView("workspace");
                else {
                  setImpactMode(tab);
                  setView("impact");
                }
              }}
            />
          )}

          {view === "history" && selected && <SnapshotsView repo={selected} />}

          {view === "impact" && selected && (
            <ImpactView
              query={impactQuery}
              showModes={false}
              repo={selected}
              target={impactTarget}
              mode={impactMode}
              onTarget={(t, m) => {
                setImpactTarget(t);
                if (m) setImpactMode(m);
              }}
              onOpenFile={(p, line) =>
                openPath(p, line ? { start: line, end: line } : null)
              }
              onAsk={prefill}
            />
          )}

          {view === "changes" && selected && (
            <ChangeRiskView
              repo={selected}
              request={changeRequest}
              onOpenFile={(p, line) => openPath(p, line ? { start: line, end: line } : null)}
            />
          )}

          {view === "settings" && (
            <SettingsView
              connection={connection}
              repos={repos}
              githubAccess={
                <GitHubAccess
                  signedIn={!!session.me?.user}
                  onAdded={(repository) =>
                    void run(async () => {
                      selectRepo(repository.id);
                      setView("overview");
                    })
                  }
                />
              }
              onDelete={deleteRepo}
              onClearConversations={() => {
                if (
                  window.confirm(
                    "Clear every conversation stored in this browser?",
                  )
                )
                  conversations.clearAll();
              }}
            />
          )}

          {view === "file" && selected && openFile && (
            <>
              <div className="tabs" role="tablist" aria-label="Open files">
                {tabs.map((path) => (
                  <div
                    key={path}
                    className={`tab ${path === openFile.path ? "active" : ""}`}
                    role="presentation"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={path === openFile.path}
                      className="tab-btn"
                      title={path}
                      onClick={() => setOpenFile({ path, range: null })}
                    >
                      <Icon name="file" size={13} />
                      {path.split("/").pop()}
                    </button>
                    <button
                      type="button"
                      className="tab-close"
                      aria-label={`Close ${path}`}
                      onClick={() => closeTab(path)}
                    >
                      <Icon name="close" size={12} />
                    </button>
                  </div>
                ))}
              </div>
              <FileView
                repoId={selected.id}
                path={openFile.path}
                range={openFile.range}
                onAsk={prefill}
              />
            </>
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
                onOpenModule={() => undefined}
              />
            ) : (
              <WorkspaceView
                repo={selected}
                files={files}
                conversation={conversation}
                draft={draft}
                onDraft={(value) =>
                  setDrafts((d) => ({ ...d, [selected.id]: value }))
                }
                composerRef={composerRef}
                onSend={send}
                onClear={() => conversations.clear(selected.id)}
                onOpenOverview={() => navigate("overview")}
                activeMessageId={panelOpen ? (focusedAnswer?.id ?? null) : null}
                activeCitation={activeCitation}
                onCite={cite}
                onShowSources={(id) => {
                  setFocus({ messageId: id, citation: null });
                  setPanelOpen(true);
                }}
                onRetry={(id) => void conversations.retry(selected.id, id)}
              />
            ))}
        </main>

        {panelOpen && (
          <>
            <button
              type="button"
              className="scrim panel-scrim"
              aria-label="Close context panel"
              tabIndex={-1}
              onClick={() => setPanelOpen(false)}
            />
            <PaneResizer
              side="right"
              label="Resize context panel"
              width={panelWidth}
              limits={PANEL_LIMITS}
              reserved={panelReserve}
              onChange={setPanelWidth}
            />
            <ContextPanel
              repo={selected}
              meta={meta}
              answer={focusedAnswer}
              activeCitation={activeCitation}
              languageOf={(p) => languageByPath.get(p)}
              onSelectCitation={(i) =>
                focusedAnswer &&
                setFocus({ messageId: focusedAnswer.id, citation: i })
              }
              onOpenFile={(p, range) => openPath(p, range ?? null)}
              onClose={() => setPanelOpen(false)}
            />
          </>
        )}

        <StatusBar
          connection={connection}
          repo={selected}
          meta={meta}
          lastLatencyMs={lastLatencyMs}
          onOpenPalette={() => setPaletteOpen(true)}
          onOpenSettings={() => navigate("settings")}
        />

        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          actions={paletteActions}
          repos={repos}
          selectedRepoId={repoId}
          files={fileList}
          canAsk={ready}
          onAsk={send}
          onSelectRepo={selectRepo}
          onOpenFile={(p) => openPath(p)}
        />
      </div>
    </SessionContext.Provider>
  );
}
