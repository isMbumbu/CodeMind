"use client";

import { useRef, useState, type FormEvent } from "react";
import type { InvestigateMode } from "../lib/intent";
import { Icon, type IconName } from "./Icon";

/** Shortcuts into one investigation, not separate tools: each only guides what the input expects. */
const SHORTCUTS: {
  mode: Exclude<InvestigateMode, "auto">;
  label: string;
  icon: IconName;
  placeholder: string;
}[] = [
  {
    mode: "understand",
    label: "Understand a feature",
    icon: "bulb",
    placeholder: "How does checkout work, from the button to the database?",
  },
  {
    mode: "impact",
    label: "Investigate a function",
    icon: "impact",
    placeholder: "A function, class, file or API route, e.g. authenticate_user",
  },
  {
    mode: "trace",
    label: "Trace an execution flow",
    icon: "graph",
    placeholder: "Where the flow starts, e.g. POST /api/orders",
  },
  {
    mode: "change",
    label: "Review a pull request",
    icon: "shield",
    placeholder: "A pull request link or number, or two commits: main...feature",
  },
];

const AUTO_PLACEHOLDER = "I want to change the authentication flow. What depends on it, and what could break?";

interface Props {
  repoName: string;
  commitSha: string | null;
  /** Indexed and analysable: something to investigate. */
  ready: boolean;
  /** Why it isn't ready, shown instead of the hint. */
  notReadyReason?: string;
  onSubmit: (text: string, mode: InvestigateMode) => Promise<string | null>;
}

/**
 * The starting point of every investigation: what the developer wants to understand or change, in
 * their words. CodeMind decides which capability answers it (see lib/intent.ts).
 */
export function InvestigateBox({ repoName, commitSha, ready, notReadyReason, onSubmit }: Props) {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<InvestigateMode>("auto");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const shortcut = SHORTCUTS.find((s) => s.mode === mode);

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setProblem(null);
    try {
      const message = await onSubmit(text, mode);
      if (message) setProblem(message);
      else setText("");
    } finally {
      setBusy(false);
    }
  };

  const choose = (next: InvestigateMode) => {
    setMode((current) => (current === next ? "auto" : next));
    setProblem(null);
    requestAnimationFrame(() => input.current?.focus());
  };

  return (
    <section className="investigate" aria-label="Investigate">
      <form onSubmit={(e) => void submit(e)}>
        <label htmlFor="investigate-input" className="investigate-label">
          What are you trying to understand or change?
        </label>
        <div className={`investigate-field ${problem ? "has-problem" : ""}`}>
          <textarea
            id="investigate-input"
            ref={input}
            rows={2}
            value={text}
            disabled={!ready}
            placeholder={shortcut?.placeholder ?? AUTO_PLACEHOLDER}
            aria-describedby="investigate-context"
            aria-invalid={problem ? true : undefined}
            onChange={(e) => {
              setText(e.target.value);
              if (problem) setProblem(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void submit();
              }
            }}
          />
          <div className="investigate-bar">
            <span id="investigate-context" className="investigate-context">
              {ready ? (
                <>
                  <Icon name="commit" size={12} />
                  {repoName}
                  {commitSha && <code>{commitSha.slice(0, 7)}</code>}
                  <span className="muted">context included</span>
                </>
              ) : (
                <span className="muted">{notReadyReason ?? "Waiting for the index"}</span>
              )}
            </span>
            <button type="submit" className="btn btn-primary" disabled={!ready || busy || !text.trim()}>
              {busy ? <span className="spinner small" aria-hidden="true" /> : <Icon name="arrowRight" size={14} />}
              Investigate
            </button>
          </div>
        </div>
        {problem && (
          <p className="investigate-problem" role="alert">
            {problem}
          </p>
        )}
      </form>
      <div className="investigate-shortcuts" role="group" aria-label="Shortcuts">
        {SHORTCUTS.map((s) => (
          <button
            key={s.mode}
            type="button"
            className={`chip ${mode === s.mode ? "active" : ""}`}
            aria-pressed={mode === s.mode}
            disabled={!ready}
            onClick={() => choose(s.mode)}
          >
            <Icon name={s.icon} size={13} />
            {s.label}
          </button>
        ))}
      </div>
    </section>
  );
}
