"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type ChatTurn, type Citation, type ErrorCode, type Me, type RetrievalMethod } from "../lib/api";

export type Message =
  | { id: string; role: "user"; text: string; at: string }
  | {
      id: string;
      role: "assistant";
      text: string;
      citations: Citation[];
      commitSha: string | null;
      /** How the excerpts were found; absent on answers stored before it was reported. */
      retrieval?: RetrievalMethod;
      retrievalNote?: string | null;
      question: string;
      at: string;
      /** Round-trip time of the request, measured in the browser. */
      ms?: number;
      /** Declined: the message was not about this repository. */
      offTopic?: boolean;
    }
  | {
      id: string;
      role: "error";
      text: string;
      question: string;
      at: string;
      code?: ErrorCode;
    };

export interface Conversation {
  messages: Message[];
  pending: boolean;
}

const EMPTY: Conversation = { messages: [], pending: false };
export const STORAGE_KEY = "codemind.conversations.v1";
const MAX_STORED_MESSAGES = 60; // per repository

type Store = Record<string, Conversation>;

/** Conversations are kept per account, so two accounts in one browser never see each other's. */
export function storageKey(owner: string): string {
  return `${STORAGE_KEY}:${owner}`;
}

/** Whose conversations these are: the signed-in user, a visitor, or the local (no sign-in) user.
 * Null while the session is still loading, so nothing is shown or saved under the wrong owner. */
export function conversationOwner(me: Me | null): string | null {
  if (me === null) return null;
  if (!me.auth_enabled) return "local";
  return me.user ? `user:${me.user.login.toLowerCase()}` : "visitor";
}

function load(owner: string): Store {
  try {
    const raw = window.localStorage.getItem(storageKey(owner));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, Message[]>;
    return Object.fromEntries(
      Object.entries(parsed).map(([repoId, messages]) => [repoId, { messages, pending: false }]),
    );
  } catch {
    return {}; // unreadable or unavailable storage: start fresh rather than fail
  }
}

function save(owner: string, store: Store) {
  try {
    const data = Object.fromEntries(
      Object.entries(store)
        .filter(([, c]) => c.messages.length > 0)
        .map(([repoId, c]) => [repoId, c.messages.slice(-MAX_STORED_MESSAGES)]),
    );
    window.localStorage.setItem(storageKey(owner), JSON.stringify(data));
  } catch {
    // Storage full or disabled: conversations still work for this session.
  }
}

const HISTORY_TURNS = 3;
const HISTORY_ANSWER_CHARS = 1500;

/** The last answered exchanges, oldest first: context for follow-ups. Declined and failed ones are left out. */
export function recentTurns(messages: Message[]): ChatTurn[] {
  const turns: ChatTurn[] = [];
  for (const m of messages) {
    if (m.role === "assistant" && !m.offTopic) {
      turns.push({
        question: m.question,
        answer: m.text.slice(0, HISTORY_ANSWER_CHARS),
      });
    }
  }
  return turns.slice(-HISTORY_TURNS);
}

const newId = () => `m${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
const now = () => new Date().toISOString();

/**
 * One conversation per repository, kept while switching between them and across reloads
 * (localStorage). Each request is tied to the repository it was asked about, so a slow answer
 * never lands in another repository's thread.
 */
export function useConversations(owner: string | null = "local") {
  // The store and whose it is, together: a save can never write one account's messages under
  // another's key, even in the render where the account changes.
  const [state, setState] = useState<{ owner: string | null; store: Store }>({
    owner: null,
    store: {},
  });
  const byRepo = state.store;
  const ownerRef = useRef<string | null>(null);
  const inFlight = useRef(new Set<string>());
  const latest = useRef(byRepo);
  latest.current = byRepo;

  // Read storage after mount (server and first client render agree), and again whenever the
  // account changes: signing out or switching accounts shows only that account's conversations.
  useEffect(() => {
    ownerRef.current = owner;
    inFlight.current.clear();
    if (owner === null) {
      setState({ owner: null, store: {} });
      return;
    }
    try {
      // The store from before conversations were kept per account: any account could read it.
      window.localStorage.removeItem(STORAGE_KEY);
    } catch {
      // storage unavailable
    }
    setState({ owner, store: load(owner) });
  }, [owner]);

  useEffect(() => {
    if (state.owner !== null && state.owner === owner) save(state.owner, state.store);
  }, [state, owner]);

  const update = useCallback((repoId: string, fn: (c: Conversation) => Conversation, forOwner: string | null) => {
    // An answer that arrives after the account changed belongs to nobody on screen: drop it.
    setState((s) =>
      s.owner !== forOwner ? s : { ...s, store: { ...s.store, [repoId]: fn(s.store[repoId] ?? EMPTY) } },
    );
  }, []);

  const request = useCallback(
    async (repoId: string, question: string, prepare: (c: Conversation) => Message[]) => {
      // Guard with a ref, not state: two Enter presses can arrive before a re-render.
      if (inFlight.current.has(repoId)) return false;
      const asker = ownerRef.current;
      if (asker === null) return false;
      inFlight.current.add(repoId);
      const history = recentTurns(latest.current[repoId]?.messages ?? []);
      update(repoId, (c) => ({ messages: prepare(c), pending: true }), asker);
      const started = performance.now();
      try {
        const data = await api.ask(repoId, question, history);
        const reply: Message = {
          id: newId(),
          role: "assistant",
          text: data.answer,
          citations: data.citations,
          commitSha: data.commit_sha,
          retrieval: data.retrieval,
          retrievalNote: data.retrieval_note ?? null,
          question,
          at: now(),
          ms: Math.round(performance.now() - started),
          offTopic: data.scope === "off_topic" || undefined,
        };
        update(repoId, (c) => ({ messages: [...c.messages, reply], pending: false }), asker);
      } catch (err) {
        const text = err instanceof Error ? err.message : "The question could not be answered.";
        const code = err instanceof ApiError ? err.code : undefined;
        const failure: Message = {
          id: newId(),
          role: "error",
          text,
          question,
          at: now(),
          code,
        };
        update(repoId, (c) => ({ messages: [...c.messages, failure], pending: false }), asker);
      } finally {
        inFlight.current.delete(repoId);
      }
      return true;
    },
    [update],
  );

  const ask = useCallback(
    (repoId: string, question: string) => {
      const q = question.trim();
      if (!q) return Promise.resolve(false);
      return request(repoId, q, (c) => [...c.messages, { id: newId(), role: "user", text: q, at: now() }]);
    },
    [request],
  );

  /** Ask a failed question again, replacing its error message. */
  const retry = useCallback(
    (repoId: string, errorId: string) => {
      const failed = latest.current[repoId]?.messages.find((m) => m.id === errorId);
      if (failed?.role !== "error") return Promise.resolve(false);
      return request(repoId, failed.question, (c) => c.messages.filter((m) => m.id !== errorId));
    },
    [request],
  );

  const clear = useCallback((repoId: string) => {
    setState((s) => {
      const next = { ...s.store };
      delete next[repoId];
      return { ...s, store: next };
    });
  }, []);

  const clearAll = useCallback(() => setState((s) => ({ ...s, store: {} })), []);

  const get = useCallback((repoId: string | null): Conversation => (repoId && byRepo[repoId]) || EMPTY, [byRepo]);

  return { get, ask, retry, clear, clearAll };
}
