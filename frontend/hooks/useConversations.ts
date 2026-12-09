"use client";

import { useCallback, useRef, useState } from "react";
import { api, Citation } from "../lib/api";

export type Message =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; text: string; citations: Citation[]; commitSha: string | null }
  | { id: string; role: "error"; text: string };

interface Conversation {
  messages: Message[];
  pending: boolean;
}

const EMPTY: Conversation = { messages: [], pending: false };

/**
 * One conversation per repository, kept while switching between them. Each request is tied to
 * the repository it was asked about, so a slow answer never lands in another repository's thread.
 */
export function useConversations() {
  const [byRepo, setByRepo] = useState<Record<string, Conversation>>({});
  const inFlight = useRef(new Set<string>());
  const counter = useRef(0);

  const nextId = () => `m${++counter.current}`;

  const update = useCallback((repoId: string, fn: (c: Conversation) => Conversation) => {
    setByRepo((all) => ({ ...all, [repoId]: fn(all[repoId] ?? EMPTY) }));
  }, []);

  const ask = useCallback(
    async (repoId: string, question: string) => {
      const q = question.trim();
      // Guard with a ref, not state: two Enter presses can arrive before a re-render.
      if (!q || inFlight.current.has(repoId)) return false;
      inFlight.current.add(repoId);
      update(repoId, (c) => ({ messages: [...c.messages, { id: nextId(), role: "user", text: q }], pending: true }));
      try {
        const data = await api.ask(repoId, q);
        update(repoId, (c) => ({
          messages: [
            ...c.messages,
            { id: nextId(), role: "assistant", text: data.answer, citations: data.citations, commitSha: data.commit_sha },
          ],
          pending: false,
        }));
      } catch (err) {
        const text = err instanceof Error ? err.message : "The question could not be answered.";
        update(repoId, (c) => ({ messages: [...c.messages, { id: nextId(), role: "error", text }], pending: false }));
      } finally {
        inFlight.current.delete(repoId);
      }
      return true;
    },
    [update],
  );

  const clear = useCallback((repoId: string) => {
    setByRepo((all) => {
      const next = { ...all };
      delete next[repoId];
      return next;
    });
  }, []);

  const get = useCallback((repoId: string | null): Conversation => (repoId && byRepo[repoId]) || EMPTY, [byRepo]);

  return { get, ask, clear };
}
