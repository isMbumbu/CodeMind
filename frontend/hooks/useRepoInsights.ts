"use client";

import { useEffect, useRef, useState } from "react";
import { detectStack, estimateRemaining, manifestPaths, type RateSample, type StackItem } from "../lib/analysis";
import { api, type Job, type SourceFile, type Snapshot } from "../lib/api";

export type Loadable<T> = { status: "idle" | "loading" } | { status: "loaded"; value: T } | { status: "error" };

/** Technologies declared in the repository's dependency manifests, read from the index. */
export function useStack(repoId: string | null, files: SourceFile[] | null): Loadable<StackItem[]> {
  const [state, setState] = useState<Loadable<StackItem[]>>({ status: "idle" });
  const paths = files ? manifestPaths(files).join("|") : null;

  useEffect(() => {
    if (!repoId || paths === null) {
      setState({ status: "idle" });
      return;
    }
    let cancelled = false;
    setState({ status: "loading" });
    const wanted = paths ? paths.split("|") : [];
    Promise.allSettled(wanted.map((p) => api.getFile(repoId, p))).then((results) => {
      if (cancelled) return;
      const manifests = results.flatMap((r) =>
        r.status === "fulfilled" ? [{ path: r.value.path, content: r.value.content }] : [],
      );
      setState({ status: "loaded", value: detectStack(manifests) });
    });
    return () => {
      cancelled = true;
    };
  }, [repoId, paths]);

  return state;
}

/** Indexed commits kept for the repository. Refetched when a new index lands. */
export function useSnapshots(repoId: string | null, indexedAt: string | null): Loadable<Snapshot[]> {
  const [state, setState] = useState<Loadable<Snapshot[]>>({ status: "idle" });
  useEffect(() => {
    if (!repoId) {
      setState({ status: "idle" });
      return;
    }
    let cancelled = false;
    api.listSnapshots(repoId).then(
      (value) => !cancelled && setState({ status: "loaded", value }),
      () => !cancelled && setState({ status: "error" }),
    );
    return () => {
      cancelled = true;
    };
  }, [repoId, indexedAt]);
  return state;
}

/** Embedding throughput and time remaining for a running job, measured from the progress
 *  observed while polling (last 30 s). Null until there is enough to measure. */
export function useJobEstimate(job: Job | null): { perSecond: number; seconds: number } | null {
  const samples = useRef<{ jobId: string; list: RateSample[] }>({
    jobId: "",
    list: [],
  });
  const [estimate, setEstimate] = useState<{
    perSecond: number;
    seconds: number;
  } | null>(null);

  useEffect(() => {
    if (!job || job.status !== "embedding") {
      setEstimate(null);
      return;
    }
    if (samples.current.jobId !== job.id) samples.current = { jobId: job.id, list: [] };
    const now = Date.now();
    const list = samples.current.list;
    if (!list.length || list[list.length - 1].done !== job.chunks_embedded)
      list.push({ at: now, done: job.chunks_embedded });
    while (list.length > 2 && now - list[0].at > 30_000) list.shift();
    setEstimate(estimateRemaining(list, job.chunks_total));
  }, [job]);

  return estimate;
}
