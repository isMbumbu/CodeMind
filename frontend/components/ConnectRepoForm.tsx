"use client";

import { FormEvent, useState } from "react";
import { Icon } from "./Icon";

interface Props {
  onSubmit: (url: string) => Promise<boolean>;
  variant?: "hero" | "compact";
  autoFocus?: boolean;
}

const EXAMPLES = ["pallets/click", "psf/requests", "tiangolo/fastapi"];
const GITHUB_URL = /^https:\/\/(www\.)?github\.com\/[\w.-]+\/[\w.-]+/;

export function ConnectRepoForm({ onSubmit, variant = "compact", autoFocus = false }: Props) {
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const looksValid = GITHUB_URL.test(url.trim());
  const id = `repo-url-${variant}`;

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
    <form className={`connect connect-${variant}`} onSubmit={submit}>
      <label htmlFor={id} className={variant === "hero" ? "field-label" : "sr-only"}>
        GitHub repository URL
      </label>
      <div className="connect-row">
        <span className="connect-input">
          <Icon name="github" size={15} />
          <input
            id={id}
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            autoFocus={autoFocus}
            placeholder="https://github.com/owner/repository"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
        </span>
        <button type="submit" className="btn btn-primary" disabled={!looksValid || submitting}>
          {submitting ? "Queuing…" : "Index"}
        </button>
      </div>
      {variant === "hero" && (
        <div className="examples">
          <span>Try</span>
          {EXAMPLES.map((name) => (
            <button type="button" className="chip" key={name} onClick={() => setUrl(`https://github.com/${name}`)}>
              {name}
            </button>
          ))}
        </div>
      )}
    </form>
  );
}
