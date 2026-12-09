import type { Repository } from "../lib/api";
import { displayState } from "../lib/format";

interface Props {
  repos: Repository[];
  loaded: boolean;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const STATE_LABEL = { ready: "Ready", indexing: "Indexing", failed: "Failed", pending: "Pending" };

export function Sidebar({ repos, loaded, selectedId, onSelect }: Props) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <span className="logo" aria-hidden="true">
          CM
        </span>
        <div>
          <b>CodeMind</b>
          <small>Codebase intelligence</small>
        </div>
      </div>
      <nav aria-label="Repositories">
        <div className="side-label">
          Repositories <span>{repos.length}</span>
        </div>
        {loaded && repos.length === 0 && <p className="side-empty">No repositories yet.</p>}
        <ul className="repo-list">
          {repos.map((r) => {
            const state = displayState(r);
            return (
              <li key={r.id}>
                <button
                  type="button"
                  className="repo"
                  aria-current={selectedId === r.id ? "true" : undefined}
                  onClick={() => onSelect(r.id)}
                  title={r.full_name}
                >
                  <span className="repo-name">{r.full_name}</span>
                  <span className={`dot dot-${state}`} />
                  <span className="sr-only">{STATE_LABEL[state]}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
    </aside>
  );
}
