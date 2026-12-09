"use client";

import { memo, useEffect, useMemo, useRef } from "react";
import { highlightLines } from "../lib/highlight";

interface Props {
  code: string;
  language?: string;
  /** Line number of the first line; omit to hide the gutter. */
  startLine?: number;
  /** Lines to mark, in the same numbering as startLine. */
  highlight?: { start: number; end: number } | null;
  /** Scroll the first highlighted line into view on mount or change. */
  scrollToHighlight?: boolean;
  className?: string;
}

/** Syntax-highlighted code with optional line numbers and a marked line range. */
export const CodeView = memo(function CodeView({
  code,
  language,
  startLine,
  highlight = null,
  scrollToHighlight = false,
  className = "",
}: Props) {
  const lines = useMemo(() => highlightLines(code.replace(/\n$/, ""), language), [code, language]);
  const first = useRef<HTMLSpanElement>(null);
  const numbered = startLine !== undefined;
  const lastNumber = (startLine ?? 1) + lines.length - 1;

  useEffect(() => {
    if (scrollToHighlight && highlight) first.current?.scrollIntoView?.({ block: "center" });
  }, [scrollToHighlight, highlight]);

  return (
    <pre
      className={`code-view ${numbered ? "numbered" : ""} ${className}`}
      style={{ ["--gutter" as string]: `${String(lastNumber).length + 1}ch` }}
    >
      <code>
        {lines.map((html, i) => {
          const n = (startLine ?? 1) + i;
          const marked = !!highlight && n >= highlight.start && n <= highlight.end;
          return (
            <span
              className={`line ${marked ? "marked" : ""}`}
              key={i}
              ref={marked && highlight && n === highlight.start ? first : undefined}
            >
              {numbered && (
                <span className="ln" aria-hidden="true">
                  {n}
                </span>
              )}
              {/* highlight.js escapes the source; this is safe markup. */}
              <span className="lc" dangerouslySetInnerHTML={{ __html: html || " " }} />
            </span>
          );
        })}
      </code>
    </pre>
  );
});
