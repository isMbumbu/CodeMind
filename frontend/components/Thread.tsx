"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef } from "react";
import type { Message } from "../hooks/useConversations";
import { citationAnchorId } from "../lib/citations";
import { CitationCard } from "./CitationCard";

// The Markdown renderer is most of the page's JavaScript and is only needed once an answer
// exists, so it is split out of the initial bundle. The chunk is requested as soon as a chat
// is shown (below), so it has normally arrived before the first answer does.
const loadAnswerBody = () => import("./AnswerBody").then((m) => m.AnswerBody);
const AnswerBody = dynamic(loadAnswerBody, { ssr: false, loading: () => null });

interface Props {
  messages: Message[];
  pending: boolean;
}

export function Thread({ messages, pending }: Props) {
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void loadAnswerBody();
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [messages.length, pending]);

  return (
    <div className="thread" role="log" aria-live="polite" aria-relevant="additions">
      {messages.map((m) => (
        <article className={`message ${m.role}`} key={m.id}>
          <div className="message-label">
            {m.role === "user" ? "You" : m.role === "error" ? "Error" : "✳ CodeMind"}
          </div>
          {m.role === "assistant" ? (
            <>
              <AnswerBody text={m.text} citations={m.citations} messageId={m.id} />
              {m.citations.length > 0 && (
                <section className="sources" aria-label="Retrieved sources">
                  <div className="sources-label">
                    {m.citations.length} retrieved excerpt{m.citations.length === 1 ? "" : "s"}
                  </div>
                  {m.citations.map((c, i) => (
                    <CitationCard key={i} citation={c} index={i} anchorId={citationAnchorId(m.id, i)} />
                  ))}
                </section>
              )}
            </>
          ) : (
            <div className="message-text">{m.text}</div>
          )}
        </article>
      ))}
      {pending && (
        <article className="message assistant" aria-busy="true">
          <div className="message-label">✳ CodeMind</div>
          <div className="message-text thinking">
            <span className="spinner" aria-hidden="true" /> Searching the repository…
          </div>
        </article>
      )}
      <div ref={end} />
    </div>
  );
}
