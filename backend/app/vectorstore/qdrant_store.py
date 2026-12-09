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
    """Every point carries `repository_id` in its payload; every query filters on it."""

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
            return
        self.client.create_collection(
            self.collection,
            vectors_config=models.VectorParams(size=self.dimension, distance=models.Distance.COSINE),
        )
        self.client.create_payload_index(
            self.collection, field_name="repository_id", field_schema=models.PayloadSchemaType.KEYWORD
        )

    def _repo_filter(self, repository_id: uuid.UUID) -> models.Filter:
        return models.Filter(
            must=[
                models.FieldCondition(key="repository_id", match=models.MatchValue(value=str(repository_id)))
            ]
        )

    def delete_repository(self, repository_id: uuid.UUID) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=self._repo_filter(repository_id)),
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

    def search(self, repository_id: uuid.UUID, vector: list[float], limit: int) -> list[ScoredPoint]:
        if not self.client.collection_exists(self.collection):
            return []
        result = self.client.query_points(
            collection_name=self.collection,
            query=vector,
            query_filter=self._repo_filter(repository_id),
            limit=limit,
            with_payload=True,
        )
        return [ScoredPoint(id=str(p.id), score=p.score, payload=p.payload or {}) for p in result.points]

    def count(self, repository_id: uuid.UUID) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        return self.client.count(
            self.collection, count_filter=self._repo_filter(repository_id), exact=True
        ).count
