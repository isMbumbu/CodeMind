"""Reciprocal rank fusion of vector and keyword results."""

import uuid

from app.retrieval.search import RRF_K, RetrievedChunk, fuse


def chunk(name: str, score: float | None = None, terms: tuple[str, ...] = ()) -> RetrievedChunk:
    return RetrievedChunk(uuid.uuid5(uuid.NAMESPACE_URL, name), name, "python", 1, 10, name, score, terms)


def test_a_chunk_both_methods_found_ranks_first_and_keeps_both_signals() -> None:
    semantic = [chunk("a", 0.8), chunk("b", 0.7)]
    keyword = [chunk("c", terms=("token",)), chunk("b", terms=("verify", "token"))]
    fused = fuse(semantic, keyword, top_k=3)
    assert [c.path for c in fused] == ["b", "a", "c"]
    assert (fused[0].score, fused[0].matched_terms) == (0.7, ("verify", "token"))
    # b: 1/(60+2) + 1/(60+2) beats a: 1/(60+1)
    assert 2 / (RRF_K + 2) > 1 / (RRF_K + 1)


def test_ties_prefer_the_vector_ranking_and_top_k_is_respected() -> None:
    fused = fuse([chunk("a", 0.9)], [chunk("k", terms=("x", "y"))], top_k=1)
    assert [c.path for c in fused] == ["a"]


def test_without_vector_hits_only_strong_keyword_matches_count() -> None:
    weak = chunk("weak", terms=("python",))
    two_words = chunk("two", terms=("python", "joke"))
    identifier = chunk("ident", terms=("verify_token",))
    assert [c.path for c in fuse([], [weak, two_words, identifier], top_k=5)] == ["two", "ident"]
    # With vector hits, keyword results only add candidates: a weak one may still be ranked.
    assert "weak" in [c.path for c in fuse([chunk("a", 0.5)], [weak], top_k=5)]


def test_each_methods_first_result_keeps_a_place() -> None:
    shared = [chunk(f"s{i}", 0.5) for i in range(3)]
    semantic = [chunk("vec-top", 0.9), *shared]
    keyword = [chunk("kw-top", terms=("a", "b")), *[chunk(f"s{i}", terms=("a",)) for i in range(3)]]
    fused = fuse(semantic, keyword, top_k=3)
    # Without protection the three shared chunks (found by both) would fill all three places.
    assert {"vec-top", "kw-top"} <= {c.path for c in fused}
    assert len(fused) == 3
