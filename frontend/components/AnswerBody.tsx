import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Citation } from "../lib/api";
import { citationAnchorId, findSupportingCitation, linkifyCitations, refFromHref } from "../lib/citations";

interface Props {
  text: string;
  citations: Citation[];
  messageId: string;
}

function revealCitation(anchorId: string) {
  const card = document.getElementById(anchorId);
  if (!(card instanceof HTMLDetailsElement)) return;
  card.open = true;
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  card.classList.remove("flash");
  void card.offsetWidth; // restart the highlight animation
  card.classList.add("flash");
}

/**
 * Renders the model's Markdown. Raw HTML is never rendered (react-markdown's default). Inline
 * references such as [src/auth.py:12-20] become chips: linked to the retrieved excerpt that
 * contains those lines, or flagged when no retrieved excerpt does.
 */
export function AnswerBody({ text, citations, messageId }: Props) {
  const components: Components = {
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
            {label} ⚠
          </span>
        );
      }
      return (
        <button
          type="button"
          className="cite-chip"
          title={`${ref.path}, lines ${ref.start}–${ref.end}`}
          onClick={() => revealCitation(citationAnchorId(messageId, index))}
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
