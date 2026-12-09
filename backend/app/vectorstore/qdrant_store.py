import uuid
from dataclasses import dataclass
from typing import Any

from qdrant_client import QdrantClient, models


class VectorStoreConfigError(Exception):
    pass


@dataclass(frozen=True)
class VectorPoint:
    id: uuid.UUID
    vector: list[float]
    payload: dict[str, Any]


@dataclass(frozen=True)
class ScoredPoint:
    id: str
    score: float
    payload: dict[str, Any]


class QdrantVectorStore:
    """Every point carries `repository_id` and `snapshot_id` in its payload. Searches filter on
    both, so a query never sees another repository or an older (or half-built) snapshot."""

    def __init__(self, client: QdrantClient, collection: str, dimension: int) -> None:
        self.client = client
        self.collection = collection
        self.dimension = dimension

    def ensure_collection(self) -> None:
        if self.client.collection_exists(self.collection):
            info = self.client.get_collection(self.collection)
            vectors = info.config.params.vectors
            size = vectors.size if isinstance(vectors, models.VectorParams) else None
            if size != self.dimension:
                raise VectorStoreConfigError(
                    f"Collection {self.collection!r} has vector size {size}, but the embedding "
                    f"model produces {self.dimension}. Use a different QDRANT_COLLECTION."
                )
        else:
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(size=self.dimension, distance=models.Distance.COSINE),
            )
        # Idempotent: also adds indexes missing from collections created by older versions.
        for field in ("repository_id", "snapshot_id"):
            self.client.create_payload_index(
                self.collection, field_name=field, field_schema=models.PayloadSchemaType.KEYWORD
            )

    @staticmethod
    def _match(key: str, value: uuid.UUID) -> models.FieldCondition:
        return models.FieldCondition(key=key, match=models.MatchValue(value=str(value)))

    def _repo_filter(self, repository_id: uuid.UUID) -> models.Filter:
        return models.Filter(must=[self._match("repository_id", repository_id)])

    def _snapshot_filter(self, repository_id: uuid.UUID, snapshot_id: uuid.UUID) -> models.Filter:
        return models.Filter(
            must=[self._match("repository_id", repository_id), self._match("snapshot_id", snapshot_id)]
        )

    def delete_repository(self, repository_id: uuid.UUID) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=self._repo_filter(repository_id)),
            wait=True,
        )

    def delete_snapshot(self, repository_id: uuid.UUID, snapshot_id: uuid.UUID) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=self._snapshot_filter(repository_id, snapshot_id)),
            wait=True,
        )

    def get_vectors(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[float]]:
        """Stored vectors by point id. Missing ids are absent from the result."""
        if not ids or not self.client.collection_exists(self.collection):
            return {}
        records = self.client.retrieve(
            self.collection, ids=[str(i) for i in ids], with_vectors=True, with_payload=False
        )
        found: dict[uuid.UUID, list[float]] = {}
        for record in records:
            vector = record.vector
            # A single unnamed dense vector; anything else is not ours.
            if isinstance(vector, list) and all(isinstance(v, float) for v in vector):
                found[uuid.UUID(str(record.id))] = [v for v in vector if isinstance(v, float)]
        return found

    def tag_untagged_points(self, repository_id: uuid.UUID, snapshot_id: uuid.UUID) -> None:
        """Give points written before snapshots existed the id of the snapshot they belong to."""
        if not self.client.collection_exists(self.collection):
            return
        self.client.set_payload(
            self.collection,
            payload={"snapshot_id": str(snapshot_id)},
            points=models.Filter(
                must=[
                    self._match("repository_id", repository_id),
                    models.IsEmptyCondition(is_empty=models.PayloadField(key="snapshot_id")),
                ]
            ),
            wait=True,
        )

    def upsert(self, points: list[VectorPoint]) -> None:
        if not points:
            return
        self.client.upsert(
            self.collection,
            points=[models.PointStruct(id=str(p.id), vector=p.vector, payload=p.payload) for p in points],
            wait=True,
        )

    def search(
        self, repository_id: uuid.UUID, snapshot_id: uuid.UUID, vector: list[float], limit: int
    ) -> list[ScoredPoint]:
        if not self.client.collection_exists(self.collection):
            return []
        result = self.client.query_points(
            collection_name=self.collection,
            query=vector,
            query_filter=self._snapshot_filter(repository_id, snapshot_id),
            limit=limit,
            with_payload=True,
        )
        return [ScoredPoint(id=str(p.id), score=p.score, payload=p.payload or {}) for p in result.points]

    def count(self, repository_id: uuid.UUID, snapshot_id: uuid.UUID | None = None) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        flt = (
            self._repo_filter(repository_id)
            if snapshot_id is None
            else self._snapshot_filter(repository_id, snapshot_id)
        )
        return self.client.count(self.collection, count_filter=flt, exact=True).count
