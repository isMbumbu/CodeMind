import type { RetrievalMethod } from "../lib/api";
import { Icon } from "./Icon";

const LABEL: Record<RetrievalMethod, string> = {
  hybrid: "Hybrid search",
  semantic: "Semantic search",
  keyword: "Keyword search",
};
const EXPLAIN: Record<RetrievalMethod, string> = {
  hybrid:
    "Excerpts were found by meaning (embeddings) and by matching words and identifiers, and the two rankings were combined.",
  semantic: "Excerpts were found by meaning: the question and the code were compared as embeddings.",
  keyword: "Excerpts were found by matching the question's words and identifiers in the code.",
};

/** How an answer's excerpts were found. Keyword search is shown in a warning tone because it can
 * miss code that answers the question in different words. */
export function RetrievalBadge({ method, note }: { method: RetrievalMethod; note: string | null }) {
  return (
    <span className={`retrieval-badge ${method}`} title={note ?? EXPLAIN[method]}>
      <Icon name={method === "keyword" ? "search" : "sparkle"} size={12} />
      {LABEL[method]}
    </span>
  );
}
