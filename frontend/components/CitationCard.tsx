import type { Citation } from "../lib/api";

interface Props {
  citation: Citation;
  anchorId: string;
  index: number;
}

/** A retrieved excerpt with real line numbers and a permalink to the indexed commit. */
export function CitationCard({ citation, anchorId, index }: Props) {
  const lines = citation.snippet.split("\n");
  const gutterWidth = String(citation.start_line + lines.length - 1).length;
  return (
    <details className="citation" id={anchorId}>
      <summary>
        <span className="citation-index">{index + 1}</span>
        <code className="citation-path" title={citation.path}>
          {citation.path}
        </code>
        <span className="citation-meta">
          L{citation.start_line}–{citation.end_line}
        </span>
        <span className="citation-meta" title="Cosine similarity between the question and this excerpt">
          {citation.score.toFixed(2)}
        </span>
        {citation.url && (
          <a
            className="citation-link"
            href={citation.url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
            aria-label={`Open ${citation.path} lines ${citation.start_line} to ${citation.end_line} on GitHub`}
          >
            GitHub ↗
          </a>
        )}
      </summary>
      <pre className="code" style={{ ["--gutter" as string]: `${gutterWidth}ch` }}>
        {lines.map((line, i) => (
          <span className="code-line" key={i}>
            <span className="code-ln" aria-hidden="true">
              {citation.start_line + i}
            </span>
            {line || " "}
          </span>
        ))}
      </pre>
    </details>
  );
}
