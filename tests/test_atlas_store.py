"""Tests for MongoDB Atlas Dev/Prod store and Voyage AI code RAG client."""
from __future__ import annotations

import json

import httpx
import pytest
from pymongo.errors import PyMongoError

from oryveta_engine.atlas_store import (
    AtlasConfig,
    AtlasStore,
    AtlasStoreError,
    VoyageEmbedder,
    chunk_repository_files,
)


class FakeCollection:
    def __init__(self, *, fail_aggregate: bool = False):
        self.docs = []
        self.fail_aggregate = fail_aggregate

    def update_one(self, flt, update, upsert=False):
        doc = update["$set"]
        for i, existing in enumerate(self.docs):
            if all(existing.get(k) == v for k, v in flt.items()):
                self.docs[i] = doc
                return
        if upsert:
            self.docs.append(doc)

    def find_one(self, flt, projection=None):
        for existing in self.docs:
            if all(existing.get(k) == v for k, v in flt.items()):
                result = dict(existing)
                if projection and projection.get("_id") == 0:
                    result.pop("_id", None)
                return result
        return None

    def bulk_write(self, ops, ordered=False):
        for op in ops:
            self.update_one(op._filter, op._doc, upsert=op._upsert)

    def aggregate(self, _pipeline):
        if self.fail_aggregate:
            raise PyMongoError("vector index missing")
        return [{"path": "app.py", "chunk_index": 0, "score": 0.99}]

    def find(self, flt, _proj=None):
        matched = [d for d in self.docs if all(d.get(k) == v for k, v in flt.items())]

        class Cursor(list):
            def limit(self, n):
                return self[:n]

        return Cursor(matched)


class FakeDB(dict):
    def __init__(self, *, fail_aggregate: bool = True):
        super().__init__()
        self["run_traces"] = FakeCollection()
        self["code_chunks"] = FakeCollection(fail_aggregate=fail_aggregate)


def test_atlas_config_dev_and_prod_isolation():
    assert AtlasConfig.from_env({}) is None
    dev = AtlasConfig.from_env({
        "ORYVETA_STAGE": "dev",
        "ORYVETA_MONGODB_URI": "mongodb+srv://user:pass@oryveta-dev-m0.cc9dh0k.mongodb.net",
    })
    assert dev is not None
    assert dev.stage == "dev"
    assert dev.database == "oryveta_dev"

    prod = AtlasConfig.from_env({
        "ORYVETA_STAGE": "production",
        "ORYVETA_MONGODB_URI": "mongodb+srv://user:pass@oryveta-prod-m0.le9ylgy.mongodb.net",
    })
    assert prod is not None
    assert prod.stage == "prod"
    assert prod.database == "oryveta_prod"

    with pytest.raises(AtlasStoreError, match="mongodb"):
        AtlasConfig.from_env({"ORYVETA_MONGODB_URI": "https://example.com"})
    with pytest.raises(AtlasStoreError, match="ORYVETA_STAGE"):
        AtlasConfig.from_env({
            "ORYVETA_STAGE": "staging",
            "ORYVETA_MONGODB_URI": "mongodb://localhost:27017",
        })


def test_voyage_embedder_and_error_mapping():
    def ok_handler(request):
        body = json.loads(request.content)
        data = [
            {"index": i, "embedding": [1.0, 0.0] if "auth" in t else [0.0, 1.0]}
            for i, t in enumerate(body["input"])
        ]
        return httpx.Response(200, json={"data": data})

    with VoyageEmbedder("va-synthetic-key-123456",
                        transport=httpx.MockTransport(ok_handler)) as embedder:
        vecs = embedder.embed_texts(["auth login", "database pool"])
        assert vecs == [[1.0, 0.0], [0.0, 1.0]]
        assert embedder.embed_texts([]) == []

    for status, code in ((401, "voyage_auth_failed"), (429, "voyage_quota_exceeded"),
                         (500, "voyage_request_failed")):
        bad = VoyageEmbedder(
            "va-synthetic-key-123456",
            transport=httpx.MockTransport(lambda _r, s=status: httpx.Response(s)),
        )
        with pytest.raises(AtlasStoreError) as exc:
            bad.embed_texts(["hello"])
        assert exc.value.code == code
        bad.close()


def test_atlas_store_trace_and_vector_search_fallback():
    def handler(request):
        body = json.loads(request.content)
        data = []
        for i, text in enumerate(body["input"]):
            vec = [1.0, 0.0] if "auth" in text.lower() else [0.0, 1.0]
            data.append({"index": i, "embedding": vec})
        return httpx.Response(200, json={"data": data})

    cfg = AtlasConfig(
        stage="dev",
        mongodb_uri="mongodb+srv://u:p@oryveta-dev-m0.cc9dh0k.mongodb.net",
        database="oryveta_dev",
        voyage_api_key="va-synthetic-key-123456",
    )
    db = FakeDB(fail_aggregate=True)
    embedder = VoyageEmbedder(cfg.voyage_api_key, transport=httpx.MockTransport(handler))
    with AtlasStore(cfg, database=db, embedder=embedder) as store:
        store.save_run_trace("proj-1", "run-1", {"status": "awaiting_approval", "tokens": 420})
        loaded = store.get_run_trace("proj-1", "run-1")
        assert loaded is not None
        assert loaded["trace"]["tokens"] == 420

        count = store.index_repository(
            "proj-1",
            "a" * 40,
            {"auth.py": "def login(): pass\n# auth flow", "math.py": "def add(a, b): return a + b"},
        )
        assert count == 2
        hits = store.search_repository("proj-1", "auth login", limit=2)
        assert hits[0]["path"] == "auth.py"
        assert hits[0]["score"] == 1.0
        assert store.search_repository("proj-1", "   ") == []


def test_chunk_repository_files_respects_overlap():
    chunks = chunk_repository_files({"a.py": "x" * 100, "empty.py": "   "}, max_chars=60, overlap=10)
    assert len(chunks) == 2
    assert chunks[0]["chunk_index"] == 0
    assert chunks[1]["chunk_index"] == 1
    with pytest.raises(ValueError):
        chunk_repository_files({"a.py": "x"}, max_chars=10, overlap=20)


def test_atlas_vector_search_success_and_error_branches():
    def ok_handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={
            "data": [{"index": i, "embedding": [0.5, 0.5]} for i in range(len(body["input"]))],
        })

    cfg = AtlasConfig(
        stage="prod",
        mongodb_uri="mongodb+srv://u:p@oryveta-prod-m0.le9ylgy.mongodb.net",
        database="oryveta_prod",
        voyage_api_key="va-synthetic-key-123456",
    )
    db = FakeDB(fail_aggregate=False)
    embedder = VoyageEmbedder(cfg.voyage_api_key, transport=httpx.MockTransport(ok_handler))
    with AtlasStore(cfg, database=db, embedder=embedder) as store:
        hits = store.search_repository("proj-1", "find auth")
        assert hits == [{"path": "app.py", "chunk_index": 0, "score": 0.99}]
        assert store.index_repository("proj-1", "a" * 40, {"empty.py": "  "}) == 0

    with pytest.raises(AtlasStoreError, match="ORYVETA_VOYAGE_API_KEY"):
        VoyageEmbedder("short")
    with pytest.raises(AtlasStoreError, match="model"):
        VoyageEmbedder("va-synthetic-key-123456", model="bad model!")
    with pytest.raises(AtlasStoreError, match="ORYVETA_MONGODB_DB"):
        AtlasConfig.from_env({
            "ORYVETA_MONGODB_URI": "mongodb://localhost:27017",
            "ORYVETA_MONGODB_DB": "bad db!",
        })

