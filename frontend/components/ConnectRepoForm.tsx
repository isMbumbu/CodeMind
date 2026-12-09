"use client";

import { FormEvent, useState } from "react";

interface Props {
  onSubmit: (url: string) => Promise<boolean>;
  compact: boolean;
}

const EXAMPLES = ["pallets/click", "psf/requests", "tiangolo/fastapi"];
const GITHUB_URL = /^https:\/\/(www\.)?github\.com\/[\w.-]+\/[\w.-]+/;

export function ConnectRepoForm({ onSubmit, compact }: Props) {
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const looksValid = GITHUB_URL.test(url.trim());

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!looksValid || submitting) return;
    setSubmitting(true);
    try {
      if (await onSubmit(url.trim())) setUrl("");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className={`connect ${compact ? "compact" : ""}`} aria-labelledby="connect-title">
      <div>
        <h2 id="connect-title">Connect a repository</h2>
        {!compact && <p>Index a public GitHub repository. CodeMind pins it to the current commit.</p>}
      </div>
      <form onSubmit={submit}>
        <label htmlFor="repo-url" className="sr-only">
          GitHub repository URL
        </label>
        <input
          id="repo-url"
          type="url"
          inputMode="url"
          autoComplete="off"
          spellCheck={false}
          placeholder="https://github.com/owner/repository"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
        <button type="submit" disabled={!looksValid || submitting}>
          {submitting ? "Queuing…" : "Index repository"}
        </button>
      </form>
      {!compact && (
        <div className="examples">
          <span>Try:</span>
          {EXAMPLES.map((name) => (
            <button type="button" key={name} onClick={() => setUrl(`https://github.com/${name}`)}>
              {name}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
