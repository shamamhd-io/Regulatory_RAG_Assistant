import json
import logging
import uuid

from app.config import QDRANT_COLLECTION, QDRANT_URL

logger = logging.getLogger(__name__)


class VectorStore:
    def __init__(self, collection: str = QDRANT_COLLECTION, url: str = QDRANT_URL):
        self.collection = collection
        self.client = None
        try:
            from qdrant_client import QdrantClient, models

            client = QdrantClient(url=url, timeout=2)
            if not client.collection_exists(collection):
                client.create_collection(
                    collection_name=collection,
                    vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),
                )
            self.client = client
            self._models = models
        except Exception as exc:
            logger.warning("Qdrant unavailable; local SQLite vectors will be used: %s", exc)

    def upsert(self, chunk_id: str, vector: list[float], payload: dict) -> None:
        if self.client is None:
            return
        self.client.upsert(
            collection_name=self.collection,
            points=[
                self._models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id)),
                    vector=vector,
                    payload={**payload, "chunk_id": chunk_id},
                )
            ],
        )

    def search(self, vector: list[float], limit: int = 20) -> list[str]:
        if self.client is None:
            return []
        results = self.client.query_points(
            collection_name=self.collection, query=vector, limit=limit, with_payload=True
        ).points
        return [
            point.payload["chunk_id"] for point in results
            if point.payload and "chunk_id" in point.payload
        ]

    def delete(self, chunk_ids: list[str]) -> None:
        if self.client is None or not chunk_ids:
            return
        self.client.delete(
            collection_name=self.collection,
            points_selector=self._models.PointIdsList(
                points=[
                    str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))
                    for chunk_id in chunk_ids
                ]
            ),
        )

    @staticmethod
    def serialize(vector: list[float]) -> str:
        return json.dumps(vector, separators=(",", ":"))