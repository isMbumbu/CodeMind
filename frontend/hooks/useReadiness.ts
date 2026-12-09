"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

export type Connection =
  | { state: "checking" }
  | { state: "ready" }
  | { state: "degraded"; failing: string[] }
  | { state: "offline" };

const CHECK_LABELS: Record<string, string> = {
  database: "PostgreSQL",
  vector_store: "Qdrant",
  queue: "Redis queue",
  openai_configured: "OpenAI API key",
};

const RECHECK_MS = 30_000;

export function useReadiness(): Connection {
  const [connection, setConnection] = useState<Connection>({ state: "checking" });

  useEffect(() => {
    let cancelled = false;
    async function check() {
      try {
        const result = await api.readiness();
        if (cancelled) return;
        const failing = Object.entries(result.checks)
          .filter(([, ok]) => !ok)
          .map(([name]) => CHECK_LABELS[name] ?? name);
        setConnection(failing.length ? { state: "degraded", failing } : { state: "ready" });
      } catch {
        if (!cancelled) setConnection({ state: "offline" });
      }
    }
    void check();
    const timer = setInterval(() => void check(), RECHECK_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  return connection;
}
