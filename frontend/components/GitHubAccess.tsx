"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  GITHUB_APP_CONNECT_URL,
  GITHUB_APP_REGISTER_URL,
  type GitHubAppStatus,
  type Repository,
  type RepositoryChoice,
} from "../lib/api";
import { Icon } from "./Icon";

interface Props {
  signedIn: boolean;
  /** Called once a repository is queued for indexing. */
  onAdded: (repository: Repository) => void;
}

/** Private and organization repositories, read through the GitHub App. */
export function GitHubAccess({ signedIn, onAdded }: Props) {
  const [status, setStatus] = useState<GitHubAppStatus | null>(null);
  const [choices, setChoices] = useState<RepositoryChoice[] | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const next = await api.githubAppStatus();
      setStatus(next);
      if (next.installations.length > 0) {
        const listed = await api.githubAppRepositories();
        setChoices(listed.repositories);
        setProblems(listed.problems);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load GitHub access.");
    }
  }, []);

  useEffect(() => {
    if (signedIn) void load();
  }, [signedIn, load]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (choices ?? []).filter((c) => !q || c.full_name.toLowerCase().includes(q));
  }, [choices, query]);

  async function add(choice: RepositoryChoice) {
    setAdding(choice.full_name);
    setError(null);
    try {
      const { repository } = await api.addPrivateRepository(choice.installation_id, choice.full_name);
      setChoices((list) => list?.map((c) => (c.full_name === choice.full_name ? { ...c, added: true } : c)) ?? null);
      onAdded(repository);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add the repository.");
    } finally {
      setAdding(null);
    }
  }

  return (
    <section className="panel gh-access" id="github-access">
      <h3 className="panel-h">
        <Icon name="github" size={15} /> Private &amp; organization repositories
      </h3>
      {!signedIn ? (
        <p className="muted small">Sign in with GitHub to add private repositories.</p>
      ) : status === null ? (
        <p className="muted small">{error ?? "Loading…"}</p>
      ) : !status.enabled ? (
        <p className="muted small">
          Not enabled on this server: it needs sign-in and <span className="mono">DATA_ENCRYPTION_KEY</span>.
        </p>
      ) : (
        <>
          <PrivacyNote status={status} />
          {!status.configured ? (
            status.can_register ? (
              <div className="gh-step">
                <p className="small">
                  First, create this server&apos;s GitHub App. GitHub shows what it may do (read code, metadata and pull
                  requests, nothing else) and asks you to confirm.
                </p>
                <a className="btn btn-primary" href={GITHUB_APP_REGISTER_URL}>
                  <Icon name="github" size={14} /> Create the GitHub App
                </a>
              </div>
            ) : (
              <p className="muted small">An admin has not set up the GitHub App on this server yet.</p>
            )
          ) : status.installations.length === 0 ? (
            <div className="gh-step">
              <p className="small">
                Install the App on your account or an organization, and choose which repositories it may read.
              </p>
              <div className="gh-actions">
                {status.install_url && (
                  <a className="btn btn-primary" href={status.install_url}>
                    <Icon name="github" size={14} /> Install on GitHub
                  </a>
                )}
                <a className="btn" href={GITHUB_APP_CONNECT_URL}>
                  Already installed? Connect
                </a>
              </div>
            </div>
          ) : (
            <>
              <div className="gh-installs">
                {status.installations.map((i) => (
                  <span key={i.id} className="gh-install">
                    <Icon name={i.account_type === "Organization" ? "folder" : "github"} size={12} />
                    {i.account_login}
                    <a href={i.manage_url} target="_blank" rel="noreferrer" className="link-btn">
                      choose repositories
                    </a>
                  </span>
                ))}
                {status.install_url && (
                  <a href={status.install_url} className="link-btn">
                    + another account or organization
                  </a>
                )}
                <a href={GITHUB_APP_CONNECT_URL} className="link-btn">
                  refresh access
                </a>
              </div>
              {problems.map((p) => (
                <p key={p} className="hint">
                  {p}
                </p>
              ))}
              <input
                className="gh-search"
                type="search"
                placeholder="Filter repositories"
                aria-label="Filter repositories"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {choices === null ? (
                <p className="muted small">Loading repositories…</p>
              ) : shown.length === 0 ? (
                <p className="muted small">
                  {choices.length === 0
                    ? "The App can't read any repositories yet. Choose some on GitHub, then refresh access."
                    : "No repository matches."}
                </p>
              ) : (
                <ul className="gh-repos">
                  {shown.map((c) => (
                    <li key={c.full_name}>
                      <span className="gh-repo-name">{c.full_name}</span>
                      {c.private && (
                        <span className="tag tag-private">
                          <Icon name="lock" size={10} /> private
                        </span>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={adding !== null}
                        onClick={() => void add(c)}
                      >
                        {adding === c.full_name ? "Queuing…" : c.added ? "Re-index" : "Add"}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          {error && <p className="hint hint-error">{error}</p>}
        </>
      )}
    </section>
  );
}

function PrivacyNote({ status }: { status: GitHubAppStatus }) {
  return (
    <p className="gh-privacy small">
      <Icon name="shield" size={13} />
      <span>
        Private code stays on this server: it is never sent to a hosted AI model.{" "}
        {status.private_chat
          ? "Questions are answered by the local model."
          : "AI questions are off for private repositories (the chat model is hosted)."}{" "}
        {status.private_semantic ? "" : "Search uses keywords. "}
        Change Risk, Change Impact and Architecture work in full.
      </span>
    </p>
  );
}
