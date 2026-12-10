"use client";

import type { ReactNode } from "react";
import type { Connection } from "../hooks/useReadiness";
import { API_URL, type Repository } from "../lib/api";
import { relativeTime } from "../lib/format";
import { Icon } from "./Icon";
import { Kbd } from "./ui";

interface Props {
  connection: Connection;
  repos: Repository[];
  onDelete: (repo: Repository) => void;
  onClearConversations: () => void;
  /** Private and organization repositories (the GitHub App), shown first. */
  githubAccess?: ReactNode;
}

const SERVICES = ["PostgreSQL", "Qdrant", "Redis queue", "Model provider"];

const SHORTCUTS: [string[], string][] = [
  [["/"], "Focus the question box"],
  [["⌘", "K"], "Switch repository"],
  [["⌘", "."], "Show or hide the context panel"],
  [["↵"], "Send question"],
  [["⇧", "↵"], "New line"],
  [["Esc"], "Close menus and drawers"],
];

export function SettingsView({ connection, repos, onDelete, onClearConversations, githubAccess }: Props) {
  const failing = connection.state === "degraded" ? connection.failing : [];
  return (
    <div className="view settings">
      {githubAccess}
      <section className="panel">
        <h3 className="panel-h">
          <Icon name="database" size={15} /> Services
        </h3>
        <p className="muted small">
          Reported by the API at <span className="mono">{API_URL}</span>, checked every 30 seconds.
        </p>
        <ul className="service-list">
          {SERVICES.map((name) => {
            const state =
              connection.state === "checking"
                ? "checking"
                : connection.state === "offline"
                  ? "unknown"
                  : failing.includes(name)
                    ? "down"
                    : "up";
            return (
              <li key={name}>
                <span className={`status-dot sd-${state}`} aria-hidden="true" />
                <span>{name}</span>
                <span className="muted">
                  {{ up: "Operational", down: "Unavailable", checking: "Checking…", unknown: "API unreachable" }[state]}
                </span>
              </li>
            );
          })}
        </ul>
        {failing.includes("Model provider") && (
          <p className="hint">
            Answers need a model provider. Check the chat and embedding settings in <span className="mono">.env</span>{" "}
            (for example <span className="mono">CHAT_API_KEY</span>, or that Ollama is running), then restart the API
            and worker.
          </p>
        )}
      </section>

      <section className="panel">
        <h3 className="panel-h">
          <Icon name="keyboard" size={15} /> Keyboard shortcuts
        </h3>
        <dl className="shortcuts">
          {SHORTCUTS.map(([keys, label]) => (
            <div key={label}>
              <dt>
                {keys.map((k) => (
                  <Kbd key={k}>{k}</Kbd>
                ))}
              </dt>
              <dd>{label}</dd>
            </div>
          ))}
        </dl>
        <p className="muted tiny">On Windows and Linux, use Ctrl instead of ⌘.</p>
      </section>

      <section className="panel">
        <h3 className="panel-h">Data</h3>
        <div className="setting-row">
          <div>
            <strong>Conversation history</strong>
            <p className="muted small">Stored in this browser only, per repository.</p>
          </div>
          <button type="button" className="btn" onClick={onClearConversations}>
            Clear all conversations
          </button>
        </div>
        {repos.map((repo) => (
          <div className="setting-row" key={repo.id}>
            <div>
              <strong className="mono">{repo.full_name}</strong>
              <p className="muted small">
                {repo.file_count.toLocaleString()} files · {repo.chunk_count.toLocaleString()} chunks · indexed{" "}
                {relativeTime(repo.indexed_at)}
              </p>
            </div>
            <button type="button" className="btn btn-danger-ghost" onClick={() => onDelete(repo)}>
              <Icon name="trash" size={14} /> Delete index
            </button>
          </div>
        ))}
      </section>
    </div>
  );
}
