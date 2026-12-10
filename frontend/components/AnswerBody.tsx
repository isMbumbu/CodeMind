import { Children, isValidElement, useId, useState, type ReactElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Citation } from "../lib/api";
import { countReferences, isStructured, splitSections, type AnswerSection, type SectionKind } from "../lib/answer";
import { findSupportingCitation, linkifyCitations, refFromHref } from "../lib/citations";
import { CodeView } from "./CodeView";
import { Icon, type IconName } from "./Icon";
import { CopyButton } from "./ui";

interface Props {
  text: string;
  citations: Citation[];
  messageId: string;
  /** Called with the index of the retrieved citation a chip refers to. */
  onCite?: (index: number) => void;
  activeCitation?: number | null;
}

// Models often write <br> inside table cells, where Markdown has no line break. Raw HTML is never
// rendered, so the tag becomes this marker and then a real <br> element (see withBreaks).
const BREAK = "\u2028";
const BR_TAG = /<br\s*\/?>/gi;

function withBreaks(children: ReactNode): ReactNode {
  return Children.map(children, (child) =>
    typeof child === "string" && child.includes(BREAK)
      ? child.split(BREAK).flatMap((part, i) => (i === 0 ? [part.trimEnd()] : [<br key={i} />, part.trimStart()]))
      : child,
  );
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
    td: ({ children }) => <td>{withBreaks(children)}</td>,
    th: ({ children }) => <th>{withBreaks(children)}</th>,
    p: ({ children }) => <p>{withBreaks(children)}</p>,
    li: ({ children }) => <li>{withBreaks(children)}</li>,
    table: ({ children }) => (
      <div className="md-table">
        <table>{children}</table>
      </div>
    ),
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
            <Icon name="alert" size={11} />
            {label}
          </span>
        );
      }
      return (
        <button
          type="button"
          className={`cite-chip ${activeCitation === index ? "active" : ""}`}
          title={`${ref.path}, lines ${ref.start}–${ref.end}: show source ${index + 1}`}
          aria-label={`Source ${index + 1}: ${label}`}
          onClick={() => onCite?.(index)}
        >
          <span className="cite-num">{index + 1}</span>
          <span className="cite-file">{fileName}</span>
          <span className="cite-lines">{ref.start === ref.end ? ref.start : `${ref.start}–${ref.end}`}</span>
        </button>
      );
    },
  };

  const render = (markdown: string) => (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
      {linkifyCitations(markdown.replace(BR_TAG, BREAK))}
    </ReactMarkdown>
  );

  const sections = splitSections(text);
  if (!isStructured(sections)) return <div className="markdown">{render(text)}</div>;
  return (
    <div className="answer-sections">
      {sections.map((s, i) => (
        <AnswerSectionView key={i} section={s} render={render} />
      ))}
    </div>
  );
}

const SECTION: Record<SectionKind, { label: string; icon: IconName }> = {
  findings: { label: "Findings", icon: "target" },
  explanation: { label: "Explanation", icon: "book" },
  risks: { label: "Risks", icon: "shield" },
  recommendations: { label: "Recommendations", icon: "bulb" },
  gaps: { label: "Not verified from the excerpts", icon: "help" },
  other: { label: "", icon: "file" },
};

/** Sections longer than this start as a preview with "Show more"; findings are always shown. */
const LONG_SECTION_CHARS = 900;

function AnswerSectionView({ section, render }: { section: AnswerSection; render: (markdown: string) => ReactNode }) {
  const meta = SECTION[section.kind];
  const label = meta.label || section.title?.replace(/[*_`]/g, "") || "";
  const long = section.kind !== "findings" && section.body.length > LONG_SECTION_CHARS;
  const [expanded, setExpanded] = useState(false);
  const refs = countReferences(section.body);
  const bodyId = useId();

  if (!section.title) return <div className="ans-lead markdown">{render(section.body)}</div>;
  return (
    <section className={`ans-sec ans-${section.kind}`} aria-label={label}>
      <h4 className="ans-sec-title">
        <span className="ans-sec-icon" aria-hidden="true">
          <Icon name={meta.icon} size={13} />
        </span>
        {label}
        {refs > 0 && (
          <span className="ans-sec-refs" title="Citations in this section">
            {refs} {refs === 1 ? "citation" : "citations"}
          </span>
        )}
      </h4>
      <div id={bodyId} className={`ans-sec-body markdown ${long && !expanded ? "is-clamped" : ""}`}>
        {render(section.body)}
      </div>
      {long && (
        <button type="button" className="ans-more" aria-expanded={expanded} aria-controls={bodyId} onClick={() => setExpanded(!expanded)}>
          <Icon name={expanded ? "chevronDown" : "chevronRight"} size={12} />
          {expanded ? "Show less" : `Show full ${label.toLowerCase()}`}
        </button>
      )}
    </section>
  );
}
