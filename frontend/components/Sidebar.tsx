"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Message } from "../hooks/useConversations";
import type { FilesState } from "../hooks/useRepoFiles";
import type { Me, Repository } from "../lib/api";
import { canIndex } from "../hooks/useSession";
import { displayState, jobProgress, shortAge } from "../lib/format";
import { ConnectRepoForm } from "./ConnectRepoForm";
import { AccountBox, SignInButton } from "./SignIn";
import { FileExplorer } from "./FileExplorer";
import { Icon, type IconName } from "./Icon";
import { Skeleton, StateDot } from "./ui";

export type View =
  | "overview"
  | "architecture"
  | "workspace"
  | "impact"
  | "changes"
  | "history"
  | "file"
  | "settings";

/** Investigate is one destination: questions (workspace) and the code graph (impact, trace). */
export const INVESTIGATE_VIEWS: readonly View[] = ["workspace", "impact"];

interface Props {
  repos: Repository[];
  loaded: boolean;
  selected: Repository | null;
  onSelectRepo: (id: string) => void;
  onIndex: (url: string) => Promise<boolean>;
  /** Open the GitHub App panel (private and organization repositories). */
  onOpenPrivate: () => void;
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

type NavItem = { view: Exclude<View, "file">; label: string; icon: IconName; also?: readonly View[] };

/** Organised around one journey: understand, investigate, assess the change. */
const NAV: { group: string | null; items: NavItem[] }[] = [
  {
    group: "Workspace",
    items: [
      { view: "overview", label: "Overview", icon: "overview" },
      { view: "workspace", label: "Investigate", icon: "search", also: INVESTIGATE_VIEWS },
      { view: "changes", label: "Change Risk", icon: "shield" },
      { view: "architecture", label: "Architecture", icon: "graph" },
    ],
  },
  {
    group: "Repository",
    items: [{ view: "history", label: "Snapshots and history", icon: "history" }],
  },
  { group: null, items: [{ view: "settings", label: "Settings", icon: "settings" }] },
];

function RepoSwitcher({
  repos,
  loaded,
  selected,
  onSelectRepo,
  onIndex,
  onOpenPrivate,
  switcherOpen,
  setSwitcherOpen,
  me,
}: Props) {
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
            <span className="switcher-avatar" aria-hidden="true">
              {selected.name.slice(0, 1).toUpperCase()}
              <StateDot state={state} />
            </span>
            <span className="switcher-text">
              <span className="switcher-name">{selected.name}</span>
              <span className="switcher-owner">{selected.full_name.split("/")[0]}</span>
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
                      {repo.private && (
                        <span className="tag tag-private" title="Private: never sent to a hosted AI model">
                          <Icon name="lock" size={10} /> private
                        </span>
                      )}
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
                <button
                  type="button"
                  className="link-btn popover-private"
                  onClick={() => {
                    setSwitcherOpen(false);
                    onOpenPrivate();
                  }}
                >
                  <Icon name="lock" size={12} /> Private or organization repository →
                </button>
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

/** A sidebar section whose open state is remembered across visits. */
function SideSection({
  id,
  label,
  count,
  grow = false,
  className = "",
  children,
}: {
  id: string;
  label: string;
  count?: number;
  grow?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const key = `codemind.sidebar.${id}`;
  const [open, setOpen] = useState(true);
  useEffect(() => setOpen(window.localStorage.getItem(key) !== "closed"), [key]);
  const toggle = () => {
    setOpen(!open);
    window.localStorage.setItem(key, open ? "closed" : "open");
  };
  const bodyId = `side-${id}`;
  return (
    <div className={`side-section ${className} ${grow && open ? "grow" : ""} ${open ? "is-open" : "is-closed"}`}>
      <button type="button" className="side-label" aria-expanded={open} aria-controls={bodyId} onClick={toggle}>
        <Icon name={open ? "chevronDown" : "chevronRight"} size={12} className="side-chevron" />
        <span>{label}</span>
        {count !== undefined && <span className="side-count">{count}</span>}
      </button>
      {open && (
        <div id={bodyId} className="side-body">
          {children}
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

      {NAV.map(({ group, items }) => (
        <div key={group ?? "other"} className="nav-group">
          {group && <span className="nav-group-label">{group}</span>}
          <ul className="nav">
            {items.map((item) => {
              const active = view === item.view || !!item.also?.includes(view);
              return (
                <li key={item.view}>
                  <button
                    type="button"
                    className={`nav-item ${active ? "active" : ""}`}
                    aria-current={active ? "page" : undefined}
                    onClick={() => onNavigate(item.view)}
                  >
                    <Icon name={item.icon} />
                    {item.label}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ))}

      <SideSection
        id="files"
        label="Files"
        count={selected && files.status === "loaded" ? files.files.length : undefined}
        grow
      >
        {selected ? (
          <FileExplorer files={files} activePath={view === "file" ? openPath : null} onOpen={onOpenFile} />
        ) : (
          <p className="side-empty">Select a repository to browse its files.</p>
        )}
      </SideSection>

      <SideSection id="recent" label="Recent questions" count={questions.length || undefined} className="recent">
        {questions.length === 0 ? (
          <p className="side-empty">Questions you ask appear here.</p>
        ) : (
          <ul className="recent-list">
            {questions.map((q) => (
              <li key={q.id}>
                <button type="button" className="recent-item" onClick={() => onJumpToMessage(q.id)} title={q.text}>
                  <span>{q.text}</span>
                  <time dateTime={q.at}>{shortAge(q.at)}</time>
                </button>
              </li>
            ))}
          </ul>
        )}
      </SideSection>
      <AccountBox me={props.me} onLogout={props.onLogout} />
    </nav>
  );
}
