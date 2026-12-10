"use client";

import { useEffect, useState } from "react";

export type Resource<T> =
  { status: "idle" } | { status: "loading" } | { status: "loaded"; value: T } | { status: "error"; message: string };

/**
 * Load `fetcher()` whenever `key` changes (null: nothing to load). A response that arrives after
 * the key changed is dropped, so a slow answer never replaces a newer one.
 */
export function useResource<T>(key: string | null, fetcher: () => Promise<T>): Resource<T> {
  const [state, setState] = useState<Resource<T>>({ status: "idle" });
  useEffect(() => {
    if (key === null) {
      setState({ status: "idle" });
      return;
    }
    let current = true;
    setState({ status: "loading" });
    fetcher().then(
      (value) => current && setState({ status: "loaded", value }),
      (err: unknown) =>
        current &&
        setState({
          status: "error",
          message: err instanceof Error ? err.message : "Could not load.",
        }),
    );
    return () => {
      current = false;
    };
    // The key identifies the request; the fetcher closes over the same values.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state;
}
