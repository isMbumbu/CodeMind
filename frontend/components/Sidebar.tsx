"use client";

import { useEffect, useRef } from "react";
import type { Message } from "../hooks/useConversations";
import type { FilesState } from "../hooks/useRepoFiles";
import type { Me, Repository } from "../lib/api";
import { canIndex } from "../hooks/useSession";
import { displayState, jobProgress } from "../lib/format";
import { ConnectRepoForm } from "./ConnectRepoForm";
import { AccountBox, SignInButton } from "./SignIn";
import { FileExplorer } from "./FileExplorer";
import { Icon, type IconName } from "./Icon";
import { Skeleton, StateDot } from "./ui";

export type View = "overview" | "architecture" | "workspace" | "impact" | "file" | "settings";

interface Props {
  repos: Repository[];
  loaded: boolean;
  selected: Repository | null;
  onSelectRepo: (id: string) => void;
  onIndex: (url: string) => Promise<boolean>;
  switcherOpen: boolean;
  setSwitcherOpen: (open: boolean) => void;
  view: View;
  onNavigate: (view: Exclude<View, "file">) => void;
  files: FilesState;
  openPath: string | null;
  onOpenFile: (path: string) => void;
  questions: Extract<Message, { role: "user" }>[];
  onJumpToMessage: (id: string) => void;
  me: Me | null;
  onLogout: () => void;
}

const STATE_TEXT = { ready: "Indexed", indexing: "Indexing", failed: "Failed", pending: "Pending" } as const;

const NAV: { view: Exclude<View, "file">; label: string; icon: IconName }[] = [
  { view: "overview", label: "Overview", icon: "overview" },
  { view: "architecture", label: "Architecture", icon: "graph" },
  { view: "workspace", label: "AI Workspace", icon: "chat" },
  { view: "impact", label: "Change Impact", icon: "impact" },
  { view: "settings", label: "Settings", icon: "settings" },
];

function RepoSwitcher({ repos, loaded, selected, onSelectRepo, onIndex, switcherOpen, setSwitcherOpen, me }: Props) {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!switcherOpen) return;
    const onPointer = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setSwitcherOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setSwitcherOpen(false);
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [switcherOpen, setSwitcherOpen]);

  const state = selected ? displayState(selected) : null;

  return (
    <div className="switcher" ref={root}>
      <button
        type="button"
        className="switcher-btn"
        aria-haspopup="listbox"
        aria-expanded={switcherOpen}
        onClick={() => setSwitcherOpen(!switcherOpen)}
        data-tooltip="Switch repository  ⌘K"
        data-tooltip-side="bottom"
      >
        {!loaded ? (
          <Skeleton width="70%" />
        ) : selected && state ? (
          <>
            <StateDot state={state} />
            <span className="switcher-text">
              <span className="switcher-owner">{selected.full_name.split("/")[0]}/</span>
              <span className="switcher-name">{selected.name}</span>
            </span>
          </>
        ) : (
          <span className="switcher-text muted">No repository</span>
        )}
        <Icon name="chevronDown" size={14} className="switcher-chevron" />
      </button>

      {switcherOpen && (
        <div className="popover" role="dialog" aria-label="Repositories">
          {repos.length > 0 && (
            <ul className="repo-list" role="listbox" aria-label="Indexed repositories">
              {repos.map((repo) => {
                const s = displayState(repo);
                return (
                  <li key={repo.id} role="option" aria-selected={repo.id === selected?.id}>
                    <button
                      type="button"
                      className={`repo-option ${repo.id === selected?.id ? "active" : ""}`}
                      onClick={() => {
                        onSelectRepo(repo.id);
                        setSwitcherOpen(false);
                      }}
                    >
                      <StateDot state={s} />
                      <span className="repo-option-name">{repo.full_name}</span>
                      {repo.is_demo && <span className="tag">demo</span>}
                      <span className="repo-option-meta">
                        {s === "indexing" && repo.latest_job ? `${jobProgress(repo.latest_job)}%` : STATE_TEXT[s]}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          <div className="popover-foot">
            {canIndex(me) ? (
              <>
                <span className="popover-label">Index a public GitHub repository</span>
                <ConnectRepoForm
                  onSubmit={async (url) => {
                    const ok = await onIndex(url);
                    if (ok) setSwitcherOpen(false);
                    return ok;
                  }}
                  autoFocus={repos.length === 0}
                />
              </>
            ) : (
              <div className="popover-signin">
                <span className="popover-label">Sign in to index your own repositories</span>
                <SignInButton compact />
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function Sidebar(props: Props) {
  const { selected, view, onNavigate, files, openPath, onOpenFile, questions, onJumpToMessage, repos } = props;
  const indexing = repos.filter((r) => displayState(r) === "indexing");

  return (
    <nav className="sidebar" aria-label="Workspace">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          <Icon name="logo" size={15} />
        </span>
        <span className="brand-name">CodeMind</span>
      </div>

      <RepoSwitcher {...props} />

      {indexing.length > 0 && (
        <div className="indexing-strip" role="status">
          <span className="spinner small" aria-hidden="true" />
          Indexing {indexing.map((r) => r.name).join(", ")}
        </div>
      )}

      <ul className="nav">
        {NAV.map((item) => (
          <li key={item.view}>
            <button
              type="button"
              className={`nav-item ${view === item.view ? "active" : ""}`}
              aria-current={view === item.view ? "page" : undefined}
              onClick={() => onNavigate(item.view)}
            >
              <Icon name={item.icon} />
              {item.label}
            </button>
          </li>
        ))}
      </ul>

      <div className="side-section grow">
        <div className="side-label">
          <span>Files</span>
          {selected && files.status === "loaded" && <span className="side-count">{files.files.length}</span>}
        </div>
        {selected ? (
          <FileExplorer files={files} activePath={view === "file" ? openPath : null} onOpen={onOpenFile} />
        ) : (
          <p className="side-empty">Select a repository to browse its files.</p>
        )}
      </div>

      <div className="side-section recent">
        <div className="side-label">
          <span>Recent analysis</span>
        </div>
        {questions.length === 0 ? (
          <p className="side-empty">Questions you ask appear here.</p>
        ) : (
          <ul className="recent-list">
            {questions.map((q) => (
              <li key={q.id}>
                <button type="button" className="recent-item" onClick={() => onJumpToMessage(q.id)} title={q.text}>
                  <Icon name="history" size={13} />
                  <span>{q.text}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <AccountBox me={props.me} onLogout={props.onLogout} />
    </nav>
  );
}
