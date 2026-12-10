import uuid

from app.retrieval.keyword import KeywordIndex, KeywordIndexCache, stem, tokenize


def test_tokenize_splits_identifiers_and_keeps_them_whole() -> None:
    assert tokenize("getUserName(user_id)") == ["getusername", "get", "user", "name", "user_id", "user", "id"]
    assert tokenize("HTTPServer") == ["httpserver", "http", "server"]


def test_inflections_meet() -> None:
    pairs = [
        ("signatures", "signature"),
        ("verified", "verify"),
        ("hashing", "hash"),
        ("hashed", "hash"),
        ("queries", "query"),
        ("running", "run"),
        ("created", "create"),
        ("classes", "class"),
    ]
    for inflected, base in pairs:
        assert stem(inflected) == stem(base), (inflected, stem(inflected), stem(base))
    # Short words and distinct identifiers stay apart.
    assert stem("bus") == "bus" and stem("status") == "status" and stem("user") != stem("users_db")


def test_tokenize_drops_question_words() -> None:
    assert tokenize("How does the code work?") == []
    assert tokenize("Where is the password checked") == ["password", "check"]
    assert tokenize("What happens when one is invalid?") == ["invalid"]


def ids(n: int) -> list[uuid.UUID]:
    return [uuid.UUID(int=i) for i in range(n)]


def test_rare_terms_outrank_common_ones() -> None:
    a, b, c = ids(3)
    index = KeywordIndex(
        [
            (a, "def render(user): return template(user)"),
            (b, "def authenticate(user, password): return verify(password)"),
            (c, "def list_users(user): return user.all()"),
        ]
    )
    hits = index.search("authenticate the user password", limit=5)
    assert hits[0].chunk_id == b
    assert set(hits[0].matched_terms) == {"authenticate", "user", "password"}


def test_weak_matches_are_cut_and_no_match_returns_nothing() -> None:
    a, b = ids(2)
    index = KeywordIndex([(a, "invoice total invoice total billing"), (b, "the user and the total")])
    assert [h.chunk_id for h in index.search("invoice billing total", limit=5)] == [a]
    assert index.search("kubernetes", limit=5) == []
    assert index.search("what is this?", limit=5) == []


def test_identifier_query_matches_its_parts() -> None:
    a, b = ids(2)
    index = KeywordIndex([(a, "function invoiceTotal(id) {}"), (b, "const label = 'invoice'")])
    assert index.search("invoice total", limit=5)[0].chunk_id == a
    assert index.search("invoiceTotal", limit=5)[0].chunk_id == a


def test_cache_builds_once_per_snapshot_and_evicts_least_recent() -> None:
    cache = KeywordIndexCache(max_snapshots=2)
    loads: list[uuid.UUID] = []

    def loader(snapshot: uuid.UUID):  # type: ignore[no-untyped-def]
        return lambda: loads.append(snapshot) or [(snapshot, "text")]

    s1, s2, s3 = ids(3)
    first = cache.get(s1, loader(s1))
    assert cache.get(s1, loader(s1)) is first
    cache.get(s2, loader(s2))
    cache.get(s1, loader(s1))  # s1 is now the most recent
    cache.get(s3, loader(s3))  # evicts s2
    cache.get(s1, loader(s1))
    cache.get(s2, loader(s2))
    assert loads == [s1, s2, s3, s2]
