"use client";

import dynamic from "next/dynamic";
import { Skeleton } from "./ui";

/**
 * CodeView with the syntax highlighter split out of the initial bundle. Used where code is shown
 * only after an interaction (an expanded source, an opened file).
 */
export const LazyCodeView = dynamic(() => import("./CodeView").then((m) => m.CodeView), {
  ssr: false,
  loading: () => (
    <div className="file-skeleton" aria-hidden="true">
      <Skeleton width="70%" height={10} />
      <Skeleton width="54%" height={10} />
      <Skeleton width="82%" height={10} />
    </div>
  ),
});
