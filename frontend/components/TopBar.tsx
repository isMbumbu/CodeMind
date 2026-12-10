"use client";

import type { Connection } from "../hooks/useReadiness";
import { useMe } from "../hooks/useSession";
import { SignInButton } from "./SignIn";
import type { Repository } from "../lib/api";
import { Icon } from "./Icon";
import { IconButton } from "./ui";

interface Props {
  repo: Repository | null;
  title: string;
  subtitle?: string;
  connection: Connection;
  panelOpen: boolean;
  onTogglePanel: () => void;
  onOpenSidebar: () => void;
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
}

function Status({ connection }: { connection: Connection }) {
  const text =
    connection.state === "checking"
      ? "Checking"
      : connection.state === "ready"
        ? "All systems ready"
        : connection.state === "offline"
          ? "API offline"
          : `Degraded: ${connection.failing.join(", ")}`;
  return (
    <span
      className={`status status-${connection.state}`}
      role="status"
      title={text}
    >
      <span className="status-dot" aria-hidden="true" />
      <span className="status-text">{text}</span>
    </span>
  );
}

export function TopBar(props: Props) {
  const me = useMe();
  const {
    repo,
    title,
    subtitle,
    connection,
    panelOpen,
    onTogglePanel,
    onOpenSidebar,
    sidebarCollapsed,
    onToggleSidebar,
  } = props;
  return (
    <header className="topbar">
      <IconButton
        icon="menu"
        label="Open sidebar"
        className="only-mobile"
        onClick={onOpenSidebar}
      />
      <IconButton
        icon="sidebar"
        label={sidebarCollapsed ? "Show sidebar" : "Hide sidebar"}
        shortcut="⌘B"
        className="only-desktop"
        aria-pressed={!sidebarCollapsed}
        onClick={onToggleSidebar}
      />
      <div className="crumbs">
        {repo && (
          <>
            <a
              className="crumb-repo"
              href={repo.source_url}
              target="_blank"
              rel="noreferrer"
              title="Open on GitHub"
            >
              {repo.full_name}
            </a>
            <span className="crumb-sep" aria-hidden="true">
              /
            </span>
          </>
        )}
        <h1
          className="crumb-title"
          title={subtitle ? `${title} ${subtitle}` : title}
        >
          {title}
          {subtitle && <span className="crumb-sub">{subtitle}</span>}
        </h1>
      </div>
      <div className="topbar-right">
        {repo?.commit_sha && (
          <a
            className="commit-chip"
            href={`${repo.source_url}/commit/${repo.commit_sha}`}
            target="_blank"
            rel="noreferrer"
            data-tooltip="Indexed commit"
          >
            <Icon name="commit" size={14} />
            {repo.commit_sha.slice(0, 7)}
          </a>
        )}
        <Status connection={connection} />
        {me && !me.user && <SignInButton compact label="Sign in" />}
        <IconButton
          icon="panel"
          label={panelOpen ? "Hide context panel" : "Show context panel"}
          shortcut="⌘."
          aria-pressed={panelOpen}
          onClick={onTogglePanel}
          tooltipSide="left"
        />
      </div>
    </header>
  );
}
