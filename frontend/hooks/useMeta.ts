"use client";

import { useEffect, useState } from "react";
import { api, type Meta } from "../lib/api";

/** Models and retrieval settings the API is running with; null until loaded or if unavailable. */
export function useMeta(): Meta | null {
  const [meta, setMeta] = useState<Meta | null>(null);
  useEffect(() => {
    let cancelled = false;
    api.meta().then(
      (m) => !cancelled && setMeta(m),
      () => undefined, // older API or offline: the UI simply omits this information
    );
    return () => {
      cancelled = true;
    };
  }, []);
  return meta;
}
