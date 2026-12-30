"""Offline-only BGE inference and a content-addressed Qdrant cache."""

import hashlib
import os
from collections import OrderedDict
from pathlib import Path
from uuid import UUID

from . import ROOT


def model_path() -> Path:
    return Path(os.environ.get("CODEPILOT_BGE_DIR") or ROOT / ".state" / "models" / "bge-small-zh-v1.5")


class BGE:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model = (folder / "model.onnx").read_bytes()
        config = (folder / "tokenizer.json").read_bytes()
        self.version = (
            "bge-cls-256-v1:" + hashlib.sha256(model).hexdigest() + hashlib.sha256(config).hexdigest()
        )
        self.tokenizer = Tokenizer.from_str(config.decode("utf8"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self.session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        self.dimension = 512

    def encode(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        batch = self.tokenizer.encode_batch(texts)
        inputs = {
            name: np.array([getattr(item, field) for item in batch], dtype=np.int64)
            for name, field in (
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
        }
        vectors = self.session.run(["sentence"], inputs)[0]
        if vectors.shape != (len(batch), self.dimension) or not np.isfinite(vectors).all():
            raise ValueError("Unexpected embedding format")
        return vectors.tolist()


class Vectors:
    """Only IDs in the current authorized SQLite snapshot are ever eligible for ranking."""

    def __init__(self, folder: Path, model_dir: Path | None = None, encoder=None):
        self.folder = folder
        self.model_dir = model_dir or model_path()
        self.override = encoder
        self._stamp = None
        self._model = None
        self.client = None
        self.queries = OrderedDict()

    def _encoder(self):
        if self.override is not None:
            return self.override
        files = [self.model_dir / name for name in ("model.onnx", "tokenizer.json")]
        stamp = tuple((s.st_mtime_ns, s.st_size, s.st_ino) for s in (p.stat() for p in files))
        if stamp != self._stamp:
            self._model = BGE(self.model_dir)
            self._stamp = stamp
        return self._model

    def rank(self, workspace, rows, get_input, query, limit, check, full):
        encoder = self._encoder()
        from qdrant_client import QdrantClient, models

        if self.client is None:
            self.client = QdrantClient(path=str(self.folder), force_disable_check_same_thread=True)
        db = self.client
        name = "code_" + workspace[:24] + "_" + hashlib.sha256(encoder.version.encode()).hexdigest()[:24]
        if not db.collection_exists(name):
            db.create_collection(
                name,
                vectors_config=models.VectorParams(size=encoder.dimension, distance=models.Distance.COSINE),
            )
        # Embeddings contain file name and symbol but never line numbers. Moving a
        # definition reuses its point. Duplicate identical blocks share one vector.
        ids = {}
        for row in rows:
            uid = str(UUID(bytes=hashlib.sha256((workspace + row["digest"]).encode()).digest()[:16]))
            ids.setdefault(uid, row)
        keys = list(ids)
        missing = []
        for i in range(0, len(keys), 256):
            batch = keys[i : i + 256]
            present = {p.id for p in db.retrieve(name, batch, with_payload=False, with_vectors=False)}
            missing.extend(k for k in batch if k not in present)
        for i in range(0, len(missing), 16):
            check()
            batch = missing[i : i + 16]
            values = encoder.encode([get_input(ids[k]) for k in batch])
            db.upsert(name, models.Batch(ids=batch, vectors=values))
        check()
        # Sweep only a complete project, after publication. Partial and denied scopes
        # must leave other paths' cache entries untouched.
        if full and db.count(name).count > len(ids):
            offset = None
            stale = []
            while True:
                page, offset = db.scroll(
                    name, limit=256, offset=offset, with_payload=False, with_vectors=False
                )
                stale.extend(p.id for p in page if p.id not in ids)
                if offset is None:
                    break
            if stale:
                db.delete(name, points_selector=stale)
        qkey = (name, hashlib.sha256(query.encode()).digest())
        if qkey not in self.queries:
            self.queries[qkey] = encoder.encode([query])[0]
            if len(self.queries) > 64:
                self.queries.popitem(last=False)
        self.queries.move_to_end(qkey)
        points = db.query_points(
            name,
            query=self.queries[qkey],
            query_filter=models.Filter(must=[models.HasIdCondition(has_id=keys)]),
            limit=limit,
            with_payload=False,
            with_vectors=False,
        ).points
        return [ids[p.id]["id"] for p in points], encoder.version, len(missing)

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        self._model = None
        self._stamp = None
        self.queries.clear()
