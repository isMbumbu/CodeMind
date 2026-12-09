"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef } from "react";
import type { Message } from "../hooks/useConversations";
import { Icon } from "./Icon";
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

const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export function messageAnchor(id: string) {
  return `message-${id}`;
}

export function Thread({ messages, pending, activeMessageId, activeCitation, onCite, onShowSources, onRetry }: Props) {
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void loadAnswerBody();
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [messages.length, pending]);

  return (
    <div className="thread" role="log" aria-live="polite" aria-relevant="additions" aria-label="Conversation">
      {messages.map((m) => {
        if (m.role === "user") {
          return (
            <article className="msg msg-user" key={m.id} id={messageAnchor(m.id)}>
              <div className="msg-avatar user" aria-hidden="true">
                You
              </div>
              <div className="msg-main">
                <div className="msg-text">{m.text}</div>
              </div>
            </article>
          );
        }
        if (m.role === "error") {
          return (
            <article className="msg msg-error" key={m.id} id={messageAnchor(m.id)} role="alert">
              <div className="msg-avatar error" aria-hidden="true">
                <Icon name="alert" size={14} />
              </div>
              <div className="msg-main">
                <div className="msg-head">
                  <strong>Could not answer</strong>
                  <span className="msg-meta">{time(m.at)}</span>
                </div>
                <div className="msg-text">{m.text}</div>
                <div className="msg-actions">
                  <button type="button" className="btn btn-sm" onClick={() => onRetry(m.id)} disabled={pending}>
                    <Icon name="retry" size={14} /> Retry
                  </button>
                </div>
              </div>
            </article>
          );
        }
        const active = m.id === activeMessageId;
        return (
          <article className={`msg msg-assistant ${active ? "active" : ""}`} key={m.id} id={messageAnchor(m.id)}>
            <div className="msg-avatar bot" aria-hidden="true">
              <Icon name="logo" size={14} />
            </div>
            <div className="msg-main">
              <div className="msg-head">
                <strong>CodeMind</strong>
                <span className="msg-meta">
                  {time(m.at)}
                  {m.commitSha && <> · {m.commitSha.slice(0, 7)}</>}
                </span>
              </div>
              <AnswerBody
                text={m.text}
                citations={m.citations}
                messageId={m.id}
                activeCitation={active ? activeCitation : null}
                onCite={(i) => onCite(m.id, i)}
              />
              <div className="msg-actions">
                {m.citations.length > 0 ? (
                  <button
                    type="button"
                    className={`btn btn-sm ${active ? "btn-active" : ""}`}
                    onClick={() => onShowSources(m.id)}
                    aria-pressed={active}
                  >
                    <Icon name="file" size={14} />
                    {m.citations.length} source{m.citations.length === 1 ? "" : "s"}
                  </button>
                ) : (
                  <span className="msg-meta">No sources retrieved</span>
                )}
                <CopyButton text={m.text} label="Copy answer" />
              </div>
            </div>
          </article>
        );
      })}
      {pending && (
        <article className="msg msg-assistant" aria-busy="true">
          <div className="msg-avatar bot pulse" aria-hidden="true">
            <Icon name="logo" size={14} />
          </div>
          <div className="msg-main">
            <div className="msg-head">
              <strong>CodeMind</strong>
              <span className="msg-meta">Retrieving code and drafting an answer…</span>
            </div>
            <div className="answer-skeleton">
              <Skeleton width="88%" />
              <Skeleton width="94%" />
              <Skeleton width="62%" />
            </div>
          </div>
        </article>
      )}
      <div ref={end} />
    </div>
  );
}
