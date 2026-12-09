import { isValidElement, type ReactElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Citation } from "../lib/api";
import { findSupportingCitation, linkifyCitations, refFromHref } from "../lib/citations";
import { CodeView } from "./CodeView";
import { CopyButton } from "./ui";

interface Props {
  text: string;
  citations: Citation[];
  messageId: string;
  /** Called with the index of the retrieved citation a chip refers to. */
  onCite?: (index: number) => void;
  activeCitation?: number | null;
}

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return textOf(node.props.children);
  return "";
}

/** A fenced code block: language label, copy button, syntax highlighting. */
function MarkdownCodeBlock({ children }: { children?: ReactNode }) {
  const code = Array.isArray(children) ? children[0] : children;
  const element = isValidElement<{ className?: string; children?: ReactNode }>(code) ? (code as ReactElement<{ className?: string; children?: ReactNode }>) : null;
  const language = /language-([\w+#-]+)/.exec(element?.props.className ?? "")?.[1];
  const source = textOf(element ? element.props.children : children).replace(/\n$/, "");
  return (
    <div className="md-code">
      <div className="md-code-bar">
        <span>{language ?? "code"}</span>
        <CopyButton text={source} label="Copy code" />
      </div>
      <CodeView code={source} language={language} />
    </div>
  );
}

/**
 * Renders the model's Markdown. Raw HTML is never rendered (react-markdown's default). Inline
 * references such as [src/auth.py:12-20] become chips: linked to the retrieved excerpt that
 * contains those lines, or flagged when no retrieved excerpt does.
 */
export function AnswerBody({ text, citations, onCite, activeCitation = null }: Props) {
  const components: Components = {
    pre: ({ children }) => <MarkdownCodeBlock>{children}</MarkdownCodeBlock>,
    a({ href, children }) {
      const ref = refFromHref(href);
      if (!ref) {
        return (
          <a href={href} target="_blank" rel="noreferrer">
            {children}
          </a>
        );
      }
      const index = findSupportingCitation(ref, citations);
      const fileName = ref.path.split("/").pop();
      const label = `${fileName}:${ref.start === ref.end ? ref.start : `${ref.start}-${ref.end}`}`;
      if (index === -1) {
        return (
          <span
            className="cite-chip unsupported"
            title={`${ref.path}:${ref.start}-${ref.end} is not among the retrieved excerpts, so this reference could not be checked.`}
          >
            {label}
            <span aria-hidden="true"> ⚠</span>
          </span>
        );
      }
      return (
        <button
          type="button"
          className={`cite-chip ${activeCitation === index ? "active" : ""}`}
          title={`${ref.path}, lines ${ref.start}–${ref.end}`}
          onClick={() => onCite?.(index)}
        >
          <span className="cite-num">{index + 1}</span>
          {label}
        </button>
      );
    },
  };

  return (
    <div className="markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {linkifyCitations(text)}
      </ReactMarkdown>
    </div>
  );
}
