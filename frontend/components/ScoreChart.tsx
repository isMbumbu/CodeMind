interface Props {
  /** Cosine similarity of each excerpt, in citation order. Only semantic matches have one. */
  scores: number[];
  threshold: number | null;
  active: number | null;
  onSelect: (index: number) => void;
}

/** Similarity of each retrieved excerpt, with the relevance cut-off the API applies. */
export function ScoreChart({ scores, threshold, active, onSelect }: Props) {
  const max = 1; // cosine similarity: bars share a fixed 0–1 scale
  return (
    <div className="score-chart">
      {threshold !== null && (
        <div className="score-legend">
          <span className="score-cut-key" aria-hidden="true" /> relevance cut-off {threshold.toFixed(2)}
        </div>
      )}
      {scores.map((score, i) => (
        <button
          type="button"
          key={i}
          className={`score-row ${active === i ? "active" : ""}`}
          onClick={() => onSelect(i)}
          aria-label={`Source ${i + 1}, similarity ${score.toFixed(3)}`}
        >
          <span className="score-idx">{i + 1}</span>
          <span className="score-track">
            <span className="score-fill" style={{ width: `${(Math.max(0, score) / max) * 100}%` }} />
            {threshold !== null && <span className="score-cut" style={{ left: `${(threshold / max) * 100}%` }} />}
          </span>
          <span className="score-val">{score.toFixed(3)}</span>
        </button>
      ))}
    </div>
  );
}
