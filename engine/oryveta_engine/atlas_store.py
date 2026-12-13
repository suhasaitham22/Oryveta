"""MongoDB Atlas + Voyage AI store for Oryveta Dev and Prod environments.

Keeps Supabase Free focused on Auth, RLS, projects, and durable work leases,
while storing verbose agent run traces and Voyage AI codebase embeddings in
MongoDB Atlas (`oryveta_dev` / `oryveta_prod`).
"""
from __future__ import annotations

import datetime
import math
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from pymongo import MongoClient, UpdateOne
from pymongo.errors import PyMongoError

VOYAGE_ORIGIN = "https://api.voyageai.com/v1"
DEFAULT_VOYAGE_MODEL = "voyage-code-3"
MAX_CHUNK_CHARS = 1800
CHUNK_OVERLAP_CHARS = 200
MAX_CHUNKS_PER_INDEX = 200
MAX_TEXTS_PER_BATCH = 32
DEFAULT_VECTOR_INDEX = "code_chunks_vector"
MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$")


class AtlasStoreError(RuntimeError):
    """Safe error raised on Atlas or Voyage configuration/transport failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AtlasConfig:
    stage: str
    mongodb_uri: str
    database: str
    voyage_api_key: str = ""
    voyage_model: str = DEFAULT_VOYAGE_MODEL

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> AtlasConfig | None:
        source = os.environ if env is None else env
        uri = (source.get("ORYVETA_MONGODB_URI") or "").strip()
        if not uri:
            return None
        parsed = urlsplit(uri)
        if parsed.scheme not in {"mongodb", "mongodb+srv"} or not parsed.netloc:
            raise AtlasStoreError("invalid_mongodb_uri",
                                  "ORYVETA_MONGODB_URI must use mongodb:// or mongodb+srv://")
        raw_stage = (source.get("ORYVETA_STAGE") or "dev").strip().lower()
        if raw_stage == "production":
            stage = "prod"
        elif raw_stage in {"dev", "prod"}:
            stage = raw_stage
        else:
            raise AtlasStoreError("invalid_stage", "ORYVETA_STAGE must be dev or prod/production")
        db_name = (source.get("ORYVETA_MONGODB_DB") or f"oryveta_{stage}").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", db_name):
            raise AtlasStoreError("invalid_db_name", "ORYVETA_MONGODB_DB contains invalid characters")
        voyage_model = (source.get("ORYVETA_VOYAGE_MODEL") or DEFAULT_VOYAGE_MODEL).strip()
        if not MODEL_NAME_RE.fullmatch(voyage_model):
            raise AtlasStoreError("invalid_voyage_model", "invalid Voyage model identifier")
        voyage_key = (source.get("ORYVETA_VOYAGE_API_KEY") or "").strip()
        return cls(
            stage=stage,
            mongodb_uri=uri,
            database=db_name,
            voyage_api_key=voyage_key,
            voyage_model=voyage_model,
        )


class VoyageEmbedder:
    """Bounded client for Voyage AI code/text embeddings."""

    def __init__(self, api_key: str, *, model: str = DEFAULT_VOYAGE_MODEL,
                 timeout: float = 30.0, transport: httpx.BaseTransport | None = None):
        if not api_key or len(api_key) < 12:
            raise AtlasStoreError("voyage_key_missing",
                                  "ORYVETA_VOYAGE_API_KEY is required for embeddings")
        if not MODEL_NAME_RE.fullmatch(model):
            raise AtlasStoreError("invalid_voyage_model", "invalid Voyage model identifier")
        self._api_key = api_key
        self.model = model
        self._http = httpx.Client(
            base_url=VOYAGE_ORIGIN,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    def __enter__(self) -> VoyageEmbedder:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def embed_texts(self, texts: list[str], *, input_type: str = "document") -> list[list[float]]:
        if input_type not in {"document", "query"}:
            raise AtlasStoreError("invalid_input_type", "input_type must be document or query")
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_TEXTS_PER_BATCH):
            batch = texts[start:start + MAX_TEXTS_PER_BATCH]
            try:
                response = self._http.post(
                    "/embeddings",
                    json={"input": batch, "model": self.model, "input_type": input_type},
                )
            except httpx.HTTPError as exception:
                raise AtlasStoreError("voyage_unreachable",
                                      "Voyage embedding endpoint could not be reached") from exception
            if response.status_code in {401, 403}:
                raise AtlasStoreError("voyage_auth_failed", "Voyage API key was rejected")
            if response.status_code == 429:
                raise AtlasStoreError("voyage_quota_exceeded", "Voyage quota or rate limit reached")
            if not response.is_success:
                raise AtlasStoreError("voyage_request_failed",
                                      f"Voyage embedding failed with HTTP {response.status_code}")
            payload = response.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list) or len(data) != len(batch):
                raise AtlasStoreError("voyage_response_invalid",
                                      "Voyage response length did not match batch")
            ordered = sorted(data, key=lambda item: item.get("index", 0))
            for item in ordered:
                vec = item.get("embedding") if isinstance(item, dict) else None
                if not isinstance(vec, list) or not vec or not all(
                        isinstance(v, (int, float)) for v in vec):
                    raise AtlasStoreError("voyage_response_invalid", "invalid embedding vector")
                vectors.append([float(v) for v in vec])
        return vectors


def chunk_repository_files(files: dict[str, str], *, max_chars: int = MAX_CHUNK_CHARS,
                           overlap: int = CHUNK_OVERLAP_CHARS) -> list[dict[str, Any]]:
    """Split repository source files into bounded, overlapping text chunks."""
    if max_chars <= overlap:
        raise ValueError("max_chars must be greater than overlap")
    chunks: list[dict[str, Any]] = []
    step = max_chars - overlap
    for path in sorted(files):
        content = files[path]
        if not content or not content.strip():
            continue
        index = 0
        offset = 0
        while offset < len(content):
            snippet = content[offset:offset + max_chars]
            chunks.append({"path": path, "chunk_index": index, "content": snippet})
            index += 1
            if len(chunks) >= MAX_CHUNKS_PER_INDEX:
                return chunks
            if offset + max_chars >= len(content):
                break
            offset += step
    return chunks


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class AtlasStore:
    """Dev/Prod MongoDB Atlas persistence for Oryveta traces and Voyage RAG."""

    def __init__(self, config: AtlasConfig, *, database: Any | None = None,
                 embedder: VoyageEmbedder | None = None):
        self.config = config
        self._client: MongoClient | None = None
        if database is not None:
            self._db = database
        else:
            self._client = MongoClient(
                config.mongodb_uri,
                connectTimeoutMS=5000,
                serverSelectionTimeoutMS=5000,
                appname=f"oryveta-{config.stage}",
            )
            self._db = self._client[config.database]
        self._embedder = embedder

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
        if self._embedder is not None:
            self._embedder.close()

    def __enter__(self) -> AtlasStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _require_embedder(self) -> VoyageEmbedder:
        if self._embedder is None:
            self._embedder = VoyageEmbedder(
                self.config.voyage_api_key, model=self.config.voyage_model,
            )
        return self._embedder

    def save_run_trace(self, project_id: str, run_id: str, trace: dict[str, Any]) -> None:
        """Persist a sanitized agent run trace in the `run_traces` collection."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        doc = {
            "project_id": project_id,
            "run_id": run_id,
            "stage": self.config.stage,
            "updated_at": now,
            "trace": trace,
        }
        try:
            self._db["run_traces"].update_one(
                {"project_id": project_id, "run_id": run_id},
                {"$set": doc},
                upsert=True,
            )
        except PyMongoError as exception:
            raise AtlasStoreError("atlas_write_failed",
                                  "could not store run trace in MongoDB Atlas") from exception

    def get_run_trace(self, project_id: str, run_id: str) -> dict[str, Any] | None:
        try:
            doc = self._db["run_traces"].find_one(
                {"project_id": project_id, "run_id": run_id},
                {"_id": 0},
            )
        except PyMongoError as exception:
            raise AtlasStoreError("atlas_read_failed",
                                  "could not read run trace from MongoDB Atlas") from exception
        return doc

    def index_repository(self, project_id: str, commit_sha: str,
                         files: dict[str, str]) -> int:
        """Chunk, embed with Voyage AI, and upsert codebase chunks into Atlas."""
        chunks = chunk_repository_files(files)
        if not chunks:
            return 0
        vectors = self._require_embedder().embed_texts(
            [c["content"] for c in chunks], input_type="document",
        )
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        ops = []
        for chunk, vec in zip(chunks, vectors, strict=True):
            filter_key = {
                "project_id": project_id,
                "commit_sha": commit_sha,
                "path": chunk["path"],
                "chunk_index": chunk["chunk_index"],
            }
            payload = {
                **filter_key,
                "content": chunk["content"],
                "embedding": vec,
                "model": self.config.voyage_model,
                "updated_at": now,
            }
            ops.append(UpdateOne(filter_key, {"$set": payload}, upsert=True))
        try:
            self._db["code_chunks"].bulk_write(ops, ordered=False)
        except PyMongoError as exception:
            raise AtlasStoreError("atlas_index_failed",
                                  "could not index repository chunks in MongoDB Atlas") from exception
        return len(ops)

    def search_repository(self, project_id: str, query: str, *, limit: int = 5,
                          vector_index: str = DEFAULT_VECTOR_INDEX) -> list[dict[str, Any]]:
        """Search indexed codebase chunks via Atlas $vectorSearch with cosine fallback."""
        if not query.strip():
            return []
        bounded_limit = max(1, min(limit, 20))
        query_vec = self._require_embedder().embed_texts([query], input_type="query")[0]
        collection = self._db["code_chunks"]
        pipeline = [
            {
                "$vectorSearch": {
                    "index": vector_index,
                    "path": "embedding",
                    "queryVector": query_vec,
                    "numCandidates": max(40, bounded_limit * 8),
                    "limit": bounded_limit,
                    "filter": {"project_id": project_id},
                },
            },
            {
                "$project": {
                    "_id": 0,
                    "path": 1,
                    "chunk_index": 1,
                    "commit_sha": 1,
                    "content": 1,
                    "score": {"$meta": "vectorSearchScore"},
                },
            },
        ]
        try:
            return list(collection.aggregate(pipeline))
        except Exception:
            # Fallback for M0 clusters before a Search index is configured or local fakes.
            candidates = list(collection.find(
                {"project_id": project_id},
                {"_id": 0, "path": 1, "chunk_index": 1, "commit_sha": 1,
                 "content": 1, "embedding": 1},
            ).limit(MAX_CHUNKS_PER_INDEX))
            scored: list[tuple[float, dict[str, Any]]] = []
            for doc in candidates:
                emb = doc.get("embedding")
                if not isinstance(emb, list):
                    continue
                score = _cosine_similarity(query_vec, emb)
                scored.append((score, {
                    "path": doc["path"],
                    "chunk_index": doc["chunk_index"],
                    "commit_sha": doc.get("commit_sha", ""),
                    "content": doc["content"],
                    "score": round(score, 6),
                }))
            scored.sort(key=lambda item: item[0], reverse=True)
            return [item[1] for item in scored[:bounded_limit]]
