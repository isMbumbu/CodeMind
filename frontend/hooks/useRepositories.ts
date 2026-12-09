"use client";

import { useCallback, useEffect, useState } from "react";
import { api, isActive, Repository } from "../lib/api";

const POLL_MS = 1500;

/** Repository list, refreshed on demand and polled while any indexing job is running. */
export function useRepositories() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const data = await api.listRepositories();
      setRepos(data);
      setLoadError(null);
      return data;
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Could not load repositories");
      return null;
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const anyActive = repos.some((r) => isActive(r.latest_job));
  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [anyActive, refresh]);

  return { repos, loaded, loadError, refresh };
}
