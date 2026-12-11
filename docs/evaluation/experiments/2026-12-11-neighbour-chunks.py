"""Experiment: insert neighbouring chunks of the top hits, under the same limit and budget."""
import sys
from statistics import mean
from sqlalchemy import select
from app.analysis.service import graph_index
from app.core.config import get_settings
from app.core.providers import get_embedder, get_keyword_cache, get_vector_store
from app.db.models import Chunk, Repository, Snapshot
from app.db.session import get_session_factory
from app.evaluation.metrics import Location, Span, hit, recall, reciprocal_rank
from app.evaluation.run import Dataset
from app.ingestion.tokens import get_tokenizer
from app.retrieval.graph_context import graph_context, merge
from app.retrieval.search import _retrieved, retrieve

s = get_settings(); count = get_tokenizer(s.chat_model).count; K = s.retrieval_top_k
store, emb, kc = get_vector_store(), get_embedder(), get_keyword_cache()

def neighbours(by_path, c, sides):
    rows = by_path.get(c.path, [])
    out = []
    if "next" in sides:
        nxt = [r for r in rows if c.start_line < r.start_line <= c.end_line + 1]
        if nxt: out.append(min(nxt, key=lambda r: r.start_line))
    if "prev" in sides:
        prv = [r for r in rows if c.start_line - 1 <= r.end_line < c.end_line and r.start_line < c.start_line]
        if prv: out.append(max(prv, key=lambda r: r.start_line))
    return [_retrieved(r, score=None) for r in out]

def expand(found, by_path, top, sides):
    out, seen = [], set()
    for i, c in enumerate(found):
        for x in [c] + (neighbours(by_path, c, sides) if i < top else []):
            if x.chunk_id not in seen:
                seen.add(x.chunk_id); out.append(x)
    return out

VARIANTS = {"baseline": (0, ()), "top1 next": (1, ("next",)), "top1 both": (1, ("next", "prev")),
            "top2 next": (2, ("next",)), "top3 next": (3, ("next",)), "top2 both": (2, ("next", "prev"))}
for path in sys.argv[1:]:
    ds = Dataset.model_validate_json(open(path).read())
    with get_session_factory()() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == ds.repository)).first()
        snap = db.get(Snapshot, repo.active_snapshot_id)
        assert snap.commit_sha == ds.commit
        idx = graph_index(db, snap.id)
        by_path = {}
        for r in db.scalars(select(Chunk).where(Chunk.snapshot_id == snap.id)):
            by_path.setdefault(r.path, []).append(r)
        res = {v: {"hit": [], "recall": [], "rr": []} for v in VARIANTS}
        res.update({v + " +graph": {"hit": [], "recall": [], "rr": []} for v in VARIANTS})
        for q in ds.retrieval:
            labels = [Location(x.path, x.start, x.end) for x in q.relevant]
            found = retrieve(db, store=store, embedder=emb, keyword_cache=kc, snapshot=snap, query=q.question,
                             top_k=K, min_score=s.min_relevance_score).chunks
            g = graph_context(db, idx, snap.id, q.question).chunks
            for v, (top, sides) in VARIANTS.items():
                e = expand(found, by_path, top, sides)
                for name, gc in ((v, []), (v + " +graph", g)):
                    sp = [Span(c.path, c.start_line, c.end_line) for c in merge(gc, e, limit=K, budget=s.answer_context_tokens, count=count)]
                    res[name]["hit"].append(hit(sp, labels, K)); res[name]["recall"].append(recall(sp, labels, K))
                    res[name]["rr"].append(reciprocal_rank(sp, labels, K))
        print(path.split("/")[-1], len(ds.retrieval), "questions")
        for name, m in res.items():
            print(f"  {name:22s} hit {mean(m['hit']):.3f}  recall {mean(m['recall']):.3f}  mrr {mean(m['rr']):.3f}")
