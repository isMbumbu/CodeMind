"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type Me } from "../lib/api";

/**
 * Who is using the app (from the API's session cookie) and their question allowance. The API
 * enforces every limit; this is only for display, refreshed after each question.
 */
export function useSession() {
  const [me, setMe] = useState<Me | null>(null);

  const refresh = useCallback(async () => {
    try {
      setMe(await api.me());
    } catch {
      // API unreachable: the connection indicator reports it; keep the last known session.
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    await api.logout();
    await refresh();
  }, [refresh]);

  return { me, refresh, logout };
}

export const SessionContext = createContext<Me | null>(null);

export function useMe(): Me | null {
  return useContext(SessionContext);
}

/** Anonymous visitors cannot index; everyone else can (local mode included). Unknown: allow, the
 * API decides. */
export function canIndex(me: Me | null): boolean {
  return me?.can_index ?? true;
}

/** An anonymous visitor with no free questions left. */
export function needsSignIn(me: Me | null): boolean {
  return me?.usage.plan === "anonymous" && me.usage.remaining === 0;
}
