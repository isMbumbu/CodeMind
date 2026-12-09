"use client";

import { useEffect, useState } from "react";
import { api, type SourceFile } from "../lib/api";

export type FilesState =
  | { status: "idle" | "loading" }
  | { status: "loaded"; files: SourceFile[] }
  | { status: "error"; message: string };

/**
 * The indexed files of a repository. Refetched when the index changes (`indexedAt`), so the
 * explorer always matches the commit that answers cite.
 */
export function useRepoFiles(repoId: string | null, indexedAt: string | null): FilesState {
  const [state, setState] = useState<FilesState>({ status: "idle" });

  useEffect(() => {
    if (!repoId || !indexedAt) {
      setState({ status: "idle" });
      return;
    }
    let cancelled = false;
    setState({ status: "loading" });
    api.listFiles(repoId).then(
      (files) => !cancelled && setState({ status: "loaded", files }),
      (err: unknown) =>
        !cancelled && setState({ status: "error", message: err instanceof Error ? err.message : "Could not load files" }),
    );
    return () => {
      cancelled = true;
    };
  }, [repoId, indexedAt]);

  return state;
}
