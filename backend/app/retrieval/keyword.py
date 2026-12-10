"""Keyword retrieval (BM25) over one snapshot's chunks.

Serves questions before a snapshot's vectors exist, and when the embedding provider is
unavailable. It needs nothing but the chunks already in PostgreSQL, so a repository can be
questioned seconds after it is parsed.

Why in-process rather than PostgreSQL full-text search: code needs identifier-aware
tokenization (`getUserName`, `get_user_name` and "user name" should match each other), which
language stemmers do not do; the tests run on SQLite; and a snapshot's chunks never change, so
an index built once per snapshot is valid until the snapshot is deleted.
"""

import math
import re
import threading
import uuid
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# Okapi BM25 parameters: the common defaults.
K1 = 1.2
B = 0.75
# Drop matches scoring below this share of the best one: they matched only weak terms.
RELATIVE_CUTOFF = 0.25

_IDENTIFIER = re.compile(r"[A-Za-z0-9_]+")
_WORD_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")

# Words that carry no signal in questions about a codebase. Applied to chunks and queries alike.
STOPWORDS = frozenset(
    """a about all also an and any are as at be been but by can could describe do does did each
    explain for from had happen happens has have how i if in into is it its just me more most my no
    not of on one only or other our please should show so some than that the their them then there
    these this those to us very was way we were what when where which while who why will with would
    you your code codebase project repo repository work works""".split()  # noqa: SIM905 (readable as prose)
)


def stem(word: str) -> str:
    """Conservative suffix folding so inflections meet: signatures/signature, verified/verify,
    hashing/hashed/hash. Deliberately light: over-stemming merges unrelated identifiers."""
    if len(word) <= 4 or word.isdigit():
        return word
    if word.endswith("ies") or word.endswith("ied"):
        return word[:-3] + "y"
    if word.endswith("sses"):
        return word[:-2]
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]  # running -> run, mapped -> map
            return word.rstrip("e") if len(word) > 4 else word
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    return word.rstrip("e") if len(word) > 4 else word


def terms_with_words(text: str) -> list[tuple[str, str]]:
    """(term, word it came from): each identifier whole (exact), plus its camelCase /
    snake_case parts (stemmed). Lower-cased; stopwords dropped."""
    pairs: list[tuple[str, str]] = []
    for identifier in _IDENTIFIER.findall(text):
        parts = [p.lower() for piece in identifier.split("_") for p in _WORD_PART.findall(piece)]
        whole = identifier.lower().strip("_")
        if len(parts) > 1 and whole:
            pairs.append((whole, whole))
        pairs.extend((stem(p), p) for p in parts if p not in STOPWORDS)
    return [(t, w) for t, w in pairs if len(t) > 1 and t not in STOPWORDS]


def tokenize(text: str) -> list[str]:
    return [term for term, _ in terms_with_words(text)]


@dataclass(frozen=True)
class KeywordHit:
    chunk_id: uuid.UUID
    score: float
    matched_terms: tuple[str, ...]


class KeywordIndex:
    """An immutable BM25 index over (chunk id, text) documents."""

    def __init__(self, documents: Iterable[tuple[uuid.UUID, str]]) -> None:
        self._ids: list[uuid.UUID] = []
        self._lengths: list[int] = []
        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for position, (chunk_id, text) in enumerate(documents):
            counts = Counter(tokenize(text))
            self._ids.append(chunk_id)
            self._lengths.append(sum(counts.values()))
            for term, frequency in counts.items():
                postings[term].append((position, frequency))
        self._postings = dict(postings)
        total = len(self._ids)
        self._average_length = (sum(self._lengths) / total) if total else 0.0
        # BM25+ style idf: always positive, so a term present everywhere still counts a little.
        self._idf = {
            term: math.log(1 + (total - len(docs) + 0.5) / (len(docs) + 0.5))
            for term, docs in self._postings.items()
        }

    def __len__(self) -> int:
        return len(self._ids)

    def search(self, query: str, limit: int) -> list[KeywordHit]:
        # Unique terms in query order, each shown to people as the word they typed.
        words = dict(reversed(terms_with_words(query)))
        terms = list(dict.fromkeys(t for t, _ in terms_with_words(query)))
        scores: dict[int, float] = defaultdict(float)
        matched: dict[int, list[str]] = defaultdict(list)
        for term in terms:
            idf = self._idf.get(term)
            if idf is None:
                continue
            for position, frequency in self._postings[term]:
                norm = K1 * (1 - B + B * self._lengths[position] / (self._average_length or 1.0))
                scores[position] += idf * frequency * (K1 + 1) / (frequency + norm)
                matched[position].append(words[term])
        if not scores:
            return []
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        floor = ranked[0][1] * RELATIVE_CUTOFF
        return [
            KeywordHit(self._ids[position], score, tuple(matched[position]))
            for position, score in ranked[:limit]
            if score >= floor
        ]


class KeywordIndexCache:
    """Built indexes by snapshot id, least recently used evicted first.

    A snapshot's chunks never change once it is served, so an entry never goes stale; deleted
    snapshots simply age out.
    """

    def __init__(self, max_snapshots: int = 8) -> None:
        self.max_snapshots = max_snapshots
        self._indexes: OrderedDict[uuid.UUID, KeywordIndex] = OrderedDict()
        self._lock = threading.Lock()

    def get(
        self, snapshot_id: uuid.UUID, load: Callable[[], Iterable[tuple[uuid.UUID, str]]]
    ) -> KeywordIndex:
        with self._lock:
            index = self._indexes.get(snapshot_id)
            if index is not None:
                self._indexes.move_to_end(snapshot_id)
                return index
            # Built under the lock: concurrent first questions about one snapshot build it once.
            index = KeywordIndex(load())
            self._indexes[snapshot_id] = index
            while len(self._indexes) > self.max_snapshots:
                self._indexes.popitem(last=False)
            return index
