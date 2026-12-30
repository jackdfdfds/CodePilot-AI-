"""Reproducible local retrieval comparison. The scorer alone uses the annotations."""

import argparse
import hashlib
import json
import math
import platform
import sqlite3
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from importlib.metadata import version
from multiprocessing import get_context
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from codepilot.workspaces import LocalProject  # noqa: E402

DIGEST = "364dae5e75720c2e6065f2d2a2e06540f89655fc5b956b7f5172bd3de0c218c5"


def score(matches, targets):
    return [
        any(
            hit["path"] == path
            and (
                line in hit["lines"]
                if "lines" in hit
                else hit["symbol"] == symbol and hit["start"] <= line <= hit["end"]
            )
            for hit in matches
        )
        for path, symbol, line in targets
    ]


def timings(ms):
    return {f"p{p}": sorted(ms)[math.ceil(p * len(ms) / 100) - 1] for p in (50, 95)}


def compare(mode, questions, folder, repeat):
    with ZipFile(HERE / "corpus.zip") as z:
        z.extractall(folder)
    service = None
    storage = folder / mode
    if mode != "literal":
        from codepilot.retrieval import SearchIndex

        service = SearchIndex(storage)
    records, warm, cold, updates = [], [], {}, {}
    model = None
    try:

        def query(name, text):
            t = perf_counter()
            view = LocalProject(folder / name, name, "")
            result = service.search(view, text, mode=mode) if service else view.find(text)
            if result.get("warning"):
                raise RuntimeError(result["warning"])
            return result, round(1000 * (perf_counter() - t), 2)

        for q in questions:
            name, text = q["corpus"], q["query"]
            result, elapsed = query(name, text)
            cold.setdefault(name, elapsed)
            top = result.pop("matches")[:5]
            hits = score(top, q["targets"])
            records.append(
                dict(
                    id=q["id"],
                    elapsed_ms=elapsed,
                    **result,
                    top5=top,
                    hits=hits,
                    any=any(hits),
                    all=all(hits),
                )
            )
        for _ in range(repeat):
            for q, rec in zip(questions, records, strict=True):
                result, elapsed = query(q["corpus"], q["query"])
                if result["matches"][:5] != rec["top5"]:
                    raise RuntimeError("Unstable hits")
                if result.get("updated") or result.get("embedded"):
                    raise RuntimeError("Unexpected repeat indexing")
                warm.append(elapsed)

        # After scoring, change one file only in this method's disposable copy.
        size = sum(p.stat().st_size for p in storage.rglob("*") if p.is_file())
        if mode in ("vector", "hybrid"):
            model = service.vectors._encoder().version
        file = folder / "v3" / "context.py"
        for change in ("blank", "rename", "delete"):
            if change == "blank":
                file.write_bytes(b"\n" + file.read_bytes())
            elif change == "rename":
                file = file.rename(file.with_name("moved.py"))
            else:
                file.unlink()
            result, elapsed = query("v3", questions[3]["query"])
            updates[change] = dict(
                elapsed_ms=elapsed,
                updated=result.get("updated", 0),
                embedded=result.get("embedded", 0),
                scanned=result["scanned"],
            )
            if mode != "literal":
                hits = [m for m in result["matches"] if m["symbol"] == "selector_config"]
                if change == "delete":
                    assert not hits
                else:
                    assert hits and hits[0]["path"] == file.name and hits[0]["start"] == 25
    finally:
        if service:
            service.close()
    return dict(
        any=sum(r["any"] for r in records),
        all=sum(r["all"] for r in records),
        cold_ms=cold,
        warm_ms=timings(warm),
        queries=len(warm),
        index_bytes=size,
        updates=updates,
        model=model,
        records=records,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--literal", action="store_true")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", type=Path, default=ROOT / ".state" / "benchmark.json")
    args = parser.parse_args()
    archive = HERE / "corpus.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST or args.repeat < 1:
        parser.error("Check corpus or repeat count.")
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf8"))
    modes = ["literal"] if args.literal else ["literal", "bm25", "vector", "hybrid"]
    report = {
        "corpus_sha256": DIGEST,
        "tokens": "未测",
        "cost": "未测",
        "modes": {},
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "packages": {
            pkg: version(pkg)
            for pkg in (
                "tree-sitter",
                "tree-sitter-python",
                "numpy",
                "qdrant-client",
                "onnxruntime",
                "tokenizers",
            )
        }
        if not args.literal
        else {},
    }
    (ROOT / ".state").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".state") as tmp:
        folder = Path(tmp)
        for mode in modes:
            # A fresh process per arm includes the same lazy imports in each cold start.
            with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
                future = pool.submit(compare, mode, questions, folder / (mode + "-run"), args.repeat)
                item = report["modes"][mode] = future.result()
            print(mode, {k: v for k, v in item.items() if k != "records"}, flush=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
