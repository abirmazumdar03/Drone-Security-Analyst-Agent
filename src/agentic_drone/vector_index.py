"""Semantic index of distinct observations in a Pinecone document-schema index."""
from __future__ import annotations

import hashlib
import time

try:
    from pinecone import Pinecone
except ImportError:  # Keep offline SQLite mode usable without Pinecone installed.
    Pinecone = None

FIELD = "chunk_field"
DIMENSION = 384
PREFIX = "frames-"


def build_records(frames) -> list[dict]:
    """One record per distinct (date, zone, description); frames stay in SQLite."""
    records: dict[tuple, dict] = {}
    for f in sorted(frames, key=lambda item: item.timestamp):
        key = (f.event_date, f.zone, f.description)
        record = records.get(key)
        if record is None:
            record = records[key] = {
                "_id": hashlib.sha1("|".join(key).encode()).hexdigest(),
                "date": f.event_date, "zone": f.zone, "description": f.description,
                "objects": list(f.objects), "frame_count": 0,
                "first_time": f.local_time, "last_time": f.local_time,
            }
        record["frame_count"] += 1
        record["last_time"] = f.local_time
    return list(records.values())


def namespace_for(records: list[dict], model_name: str) -> str:
    digest = hashlib.sha256(model_name.encode())
    for r in sorted(records, key=lambda item: item["_id"]):
        digest.update(repr(sorted(r.items())).encode())
    return PREFIX + digest.hexdigest()[:12]


class VectorIndex:
    def __init__(self, api_key: str, index_name: str, embeddings, model_name: str, client=None,
                 dense_vector_query_cls=None):
        self.embeddings, self.model_name, self.namespace = embeddings, model_name, None
        self.dense_vector_query_cls = dense_vector_query_cls
        if client is None and Pinecone is None:
            raise RuntimeError("Pinecone client is not installed")
        pc = client or Pinecone(api_key=api_key)
        if not pc.has_index(index_name):
            raise ValueError(f"Pinecone index '{index_name}' not found. Check INDEX_NAME.")
        field = pc.indexes.describe(index_name).schema.fields.get(FIELD)
        if field is None or field.dimension != DIMENSION or field.metric != "cosine":
            raise ValueError(f"Index '{index_name}' needs field '{FIELD}' ({DIMENSION} dim, cosine).")
        self.index = pc.index(index_name)

    def _count(self, namespace: str) -> int:
        try:
            return sum(1 for _ in self.index.documents.list(namespace=namespace))
        except Exception as error:
            if getattr(error, "status_code", None) == 404:  # namespace not written yet
                return 0
            raise

    def sync(self, records: list[dict], timeout: float = 120) -> int:
        namespace = namespace_for(records, self.model_name)
        if self._count(namespace) < len(records):
            texts = [f"Zone: {r['zone']}. {r['description']}" for r in records]
            vectors = self.embeddings.embed_documents(texts)
            result = self.index.documents.batch_upsert(
                namespace=namespace,
                documents=[{**r, FIELD: v} for r, v in zip(records, vectors)],
                batch_size=50, show_progress=False,
            )
            if result.has_errors:
                raise RuntimeError(f"Upsert failed for {result.failed_item_count} records: {result.errors[0]}")
            deadline = time.monotonic() + timeout
            while self._count(namespace) < len(records):  # writes are asynchronous
                if time.monotonic() > deadline:
                    raise TimeoutError("Pinecone did not show all records in time.")
                time.sleep(3)
        self.namespace = namespace
        self._drop_old()
        return len(records)

    def _drop_old(self) -> None:
        try:
            old = [ns.name for page in self.index.list_namespaces(prefix=PREFIX)
                   for ns in page.namespaces if ns.name != self.namespace]
            for name in old:
                self.index.documents.delete(namespace=name, delete_all=True)
        except Exception as error:  # cleanup must not break a successful sync
            print(f"Old namespace cleanup skipped: {type(error).__name__}")

    def search(self, query: str, *, date=None, zone=None, object_type=None, k: int = 10) -> list[dict]:
        query_type = self.dense_vector_query_cls
        if query_type is None:
            from pinecone import DenseVectorQuery as query_type
        filters = {}
        if date:
            filters["date"] = {"$eq": date}
        if zone:
            filters["zone"] = {"$eq": zone}
        if object_type:
            filters["objects"] = {"$in": [object_type]}
        response = self.index.documents.search(
            namespace=self.namespace, top_k=k, include_fields=["*"], filter=filters or None,
            score_by=[query_type(values=self.embeddings.embed_query(query), field=FIELD)],
        )
        return [{key: value for key, value in m.to_dict().items() if key != FIELD} for m in response.matches]
