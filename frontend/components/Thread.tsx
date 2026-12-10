"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef } from "react";
import type { Message } from "../hooks/useConversations";
import { Icon } from "./Icon";
import { RetrievalBadge } from "./RetrievalBadge";
import { SignInCard } from "./SignIn";
import { CopyButton, Skeleton } from "./ui";

// The Markdown renderer and syntax highlighter are most of the page's JavaScript and are only
// needed once an answer exists, so they are split out of the initial bundle and requested as
// soon as the workspace is shown.
const loadAnswerBody = () => import("./AnswerBody").then((m) => m.AnswerBody);
const AnswerBody = dynamic(loadAnswerBody, {
  ssr: false,
  loading: () => (
    <div className="answer-skeleton">
      <Skeleton width="92%" />
      <Skeleton width="78%" />
    </div>
  ),
});

interface Props {
  messages: Message[];
  pending: boolean;
  activeMessageId: string | null;
  activeCitation: number | null;
  onCite: (messageId: string, index: number) => void;
  onShowSources: (messageId: string) => void;
  onRetry: (errorId: string) => void;
}

const time = (iso: string) =>
  new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export function messageAnchor(id: string) {
  return `message-${id}`;
}

export function Thread({
  messages,
  pending,
  activeMessageId,
  activeCitation,
  onCite,
  onShowSources,
  onRetry,
}: Props) {
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void loadAnswerBody();
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [messages.length, pending]);

  return (
    <div
      className="thread"
      role="log"
      aria-live="polite"
      aria-relevant="additions"
      aria-label="Conversation"
    >
      {messages.map((m) => {
        if (m.role === "user") {
          return (
            <article
              className="turn turn-user"
              key={m.id}
              id={messageAnchor(m.id)}
              aria-label="Your question"
            >
              <div className="turn-q">{m.text}</div>
              <time className="turn-time" dateTime={m.at}>
                {time(m.at)}
              </time>
            </article>
          );
        }
        if (m.role === "error" && m.code === "login_required") {
          return (
            <article className="turn" key={m.id} id={messageAnchor(m.id)}>
              <SignInCard title="Sign in to keep asking" message={m.text} />
            </article>
          );
        }
        if (m.role === "error") {
          return (
            <article
              className="turn turn-out turn-error"
              key={m.id}
              id={messageAnchor(m.id)}
              role="alert"
            >
              <header className="out-head">
                <span className="out-tag err">
                  <Icon name="alert" size={12} />{" "}
                  {m.code === "daily_limit"
                    ? "Daily limit reached"
                    : "Could not answer"}
                </span>
                <span className="out-meta">{time(m.at)}</span>
              </header>
              <div className="out-body err-text">{m.text}</div>
              {m.code !== "daily_limit" && (
                <footer className="out-foot">
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => onRetry(m.id)}
                    disabled={pending}
                  >
                    <Icon name="retry" size={13} /> Retry
                  </button>
                </footer>
              )}
            </article>
          );
        }
        const active = m.id === activeMessageId;
        return (
          <article
            className={`turn turn-out ${active ? "active" : ""}`}
            key={m.id}
            id={messageAnchor(m.id)}
            aria-label="Answer"
          >
            <header className="out-head">
              <span className="out-tag">
                <span className="out-mark" aria-hidden="true">
                  <Icon name="logo" size={11} />
                </span>
                CodeMind
              </span>
              {m.retrieval && (
                <RetrievalBadge
                  method={m.retrieval}
                  note={m.retrievalNote ?? null}
                />
              )}
              <span className="out-meta">
                {[
                  m.ms !== undefined ? `${(m.ms / 1000).toFixed(1)}s` : null,
                  m.commitSha ? m.commitSha.slice(0, 7) : null,
                  time(m.at),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </header>
            <div className="out-body">
              <AnswerBody
                text={m.text}
                citations={m.citations}
                messageId={m.id}
                activeCitation={active ? activeCitation : null}
                onCite={(i) => onCite(m.id, i)}
              />
            </div>
            <footer className="out-foot">
              {m.citations.length > 0 ? (
                <button
                  type="button"
                  className={`sources-btn ${active ? "is-active" : ""}`}
                  onClick={() => onShowSources(m.id)}
                  aria-pressed={active}
                >
                  <Icon name="panel" size={13} /> {m.citations.length} source
                  {m.citations.length === 1 ? "" : "s"}
                </button>
              ) : m.offTopic ? (
                <span className="out-meta">
                  Outside this repository · not answered
                </span>
              ) : (
                <span className="out-meta">
                  No excerpt matched the question closely enough
                </span>
              )}
              <CopyButton text={m.text} label="Copy answer" />
            </footer>
          </article>
        );
      })}
      {pending && (
        <article
          className="turn turn-out running"
          aria-busy="true"
          aria-label="Answer in progress"
        >
          <header className="out-head">
            <span className="out-tag">
              <span className="spinner small" aria-hidden="true" /> Working
            </span>
            <span className="out-meta">
              Searching the code, then drafting a cited answer
            </span>
          </header>
          <div className="out-body answer-skeleton">
            <Skeleton width="88%" />
            <Skeleton width="94%" />
            <Skeleton width="62%" />
          </div>
        </article>
      )}
      <div ref={end} />
    </div>
  );
}
