"""Scoped, disposable local retrieval. No stored row can grant access to a file."""

import keyword
import re
import sqlite3
import sys
import threading
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .chunks import CAMEL, split, tokens
from .store import Stopped
from .tools import TaskFailure
from .vectors import Vectors
from .workspaces import MAX_SEARCH_BYTES, MAX_SEARCH_FILES, LocalProject, text_version

VERSION = "v4-2"
CANDIDATES = 30
TOP = 5
MAX_CHUNKS = 12000
VECTOR_LIMIT = 4096
TEST_QUERY = re.compile(r"测试|单测|覆盖|断言|\b(?:tests?|coverage|assertions?)\b", re.I)
TEST_FILE = re.compile(r"(?:^|[/._-])(?:tests?|specs?)(?:[/._-]|$)", re.I)
ASSERTION = re.compile(r"\b(?:assert\w*|expect|should|raises)\b", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks(
 id INTEGER PRIMARY KEY, path TEXT NOT NULL, symbol TEXT NOT NULL,
 start INTEGER NOT NULL, end INTEGER NOT NULL, digest TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_path ON chunks(path);
CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(
 filename, symbol, body, tokenize="unicode61 tokenchars '_'"
);
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TEMP TABLE allowed(path TEXT PRIMARY KEY);
"""


def passage(path, symbol, text):
    # The general-purpose Chinese encoder has a short context. Keep names, comments
    # and messages near the front rather than filling it with repeated syntax.
    title = " ".join(
        re.findall(r"[a-zA-Z]{2,}|[\u3400-\u9fff]+", CAMEL.sub(" ", symbol + " " + path).lower())
    )
    words = re.findall(r"[a-zA-Z]{3,}|[\u3400-\u9fff]+", CAMEL.sub(" ", text).lower())
    summary = " ".join(
        dict.fromkeys(
            w
            for w in words
            if not keyword.iskeyword(w) and w not in {"self", "str", "int", "bool", "none", "true", "false"}
        )
    )
    return title + " " + summary[:500]


def _sync_file(db, path, lines, version):
    old = defaultdict(deque)
    for row in db.execute("SELECT * FROM chunks WHERE path=? ORDER BY start", (path,)):
        old[row["digest"]].append(row)
    for chunk in split(path, lines):
        digest = text_version(
            "\0".join((path, chunk.symbol, chunk.text, passage(path, chunk.symbol, chunk.text)))
        )
        if old[digest]:
            previous = old[digest].popleft()
            if (chunk.start, chunk.end) != (previous["start"], previous["end"]):
                db.execute(
                    "UPDATE chunks SET start=?,end=? WHERE id=?", (chunk.start, chunk.end, previous["id"])
                )
            continue
        key = db.execute(
            "INSERT INTO chunks(path,symbol,start,end,digest) VALUES(?,?,?,?,?)",
            (path, chunk.symbol, chunk.start, chunk.end, digest),
        ).lastrowid
        db.execute(
            "INSERT INTO terms(rowid,filename,symbol,body) VALUES(?,?,?,?)",
            (key, " ".join(tokens(path)), " ".join(tokens(chunk.symbol)), " ".join(tokens(chunk.text))),
        )
    for obsolete in old.values():
        for row in obsolete:
            db.execute("DELETE FROM terms WHERE rowid=?", (row["id"],))
            db.execute("DELETE FROM chunks WHERE id=?", (row["id"],))
    db.execute("INSERT OR REPLACE INTO files VALUES(?,?)", (path, version))


def _bm25(db, query):
    words = list(dict.fromkeys(tokens(query)))
    if not words:
        return []
    expr = " OR ".join(f'"{word}"' for word in words)
    # The authorized set is joined before applying the candidate budget.
    return [
        r[0]
        for r in db.execute(
            """
        SELECT chunks.id FROM terms JOIN chunks ON chunks.id=terms.rowid
        JOIN allowed ON allowed.path=chunks.path
        WHERE terms MATCH ? ORDER BY bm25(terms, 1.5, 8.0, 1.0), chunks.path, chunks.start LIMIT ?
        """,
            (expr, CANDIDATES),
        )
    ]


def _rrf(*lists):
    scores = defaultdict(float)
    for ranking in lists:
        for rank, key in enumerate(ranking, 1):
            scores[key] += 1 / (3 + rank)
    return sorted(scores, key=scores.get, reverse=True)


def _with_calls(ranked, rows, body):
    """Keep the three strongest hits. Reserve two slots for closely related code."""
    if not ranked:
        return ranked
    definitions = defaultdict(list)
    for row in rows.values():
        name = row["symbol"].rsplit(".", 1)[-1]
        if (
            len(name) >= 3
            and not name.startswith("__")
            and not name[0].isupper()
            and not any(hasattr(cls, name) for cls in (dict, list, set, str))
        ):
            definitions[name].append(row["id"])

    def callees(key):
        # A common method name is not sufficient evidence for a particular definition.
        names = re.findall(r"(?<!\w)(?:(\w+)\.)?([^\W\d]\w*)\s*\(", body(rows[key]))
        return {
            definitions[n][0]
            for mod, n in names
            if mod not in sys.stdlib_module_names and len(definitions.get(n, ())) == 1
        } - {key}

    seeds = ranked[:3]
    order = {k: i for i, k in enumerate(ranked)}

    def priority(k):
        return (order.get(k, len(rows)), rows[k]["path"], rows[k]["start"])

    def caller(key):
        name = rows[key]["symbol"].rsplit(".", 1)[-1]
        if name not in definitions:
            return None
        call = re.compile(r"(?<!\w)" + re.escape(name) + r"\s*\(")
        callers = []
        for other in rows.values():
            if other["symbol"] and other["symbol"].rsplit(".", 1)[-1] != name and call.search(body(other)):
                callers.append(other["id"])
                if len(callers) > 4:
                    return None
        terms = set(tokens(name))
        return min(
            callers,
            key=lambda k: (-len(terms.intersection(tokens(rows[k]["symbol"]))), priority(k)),
            default=None,
        )

    # Look through one wrapper. A helper reached from separate hits is stronger
    # evidence than an incidental mention in just one of them.
    support = Counter()
    direct = set()
    reverse = []
    for key in seeds:
        if not rows[key]["symbol"] or rows[key]["symbol"].rsplit(".", 1)[-1].startswith("__"):
            continue
        children = callees(key)
        direct.update(children)
        support.update(children.union(*(callees(k) for k in sorted(children, key=priority)[:8])))
        parent = caller(key)
        if parent is not None:
            reverse.append(parent)
    common = sorted((k for k, n in support.items() if n > 1), key=priority)
    # A call that was independently retrieved is stronger than an unranked caller.
    links = common + sorted(direct.intersection(order) | set(reverse), key=priority)
    if len(set(links) - set(seeds)) < 2 and reverse:
        parent = caller(reverse[0])
        if parent is not None:
            links.append(parent)
    return list(dict.fromkeys([*seeds, *links, *ranked]))


def _with_tests(ranked, rows, body):
    """Link likely definitions to actual calls in tests. No project-specific vocabulary."""

    def test(row):
        name = row["symbol"].split(".")[-1].casefold()
        return name.startswith("test") or TEST_FILE.search(row["path"])

    tests = [r for r in rows.values() if test(r)]
    for key in [k for k in ranked if rows[k]["symbol"] and not test(rows[k])][:5]:
        name = rows[key]["symbol"].rsplit(".", 1)[-1]
        if len(name) < 2 or name.startswith("__"):
            continue
        call = re.compile(r"(?<!\w)" + re.escape(name) + r"\s*\(")
        related = []
        for row in tests:
            text = body(row)
            if call.search(text):
                related.append((not ASSERTION.search(text), row["id"]))
        if related:
            order = {k: i for i, k in enumerate(ranked)}
            related.sort(key=lambda pair: (pair[0], order.get(pair[1], len(ranked))))
            return list(dict.fromkeys([key, *(k for _, k in related[:4]), *ranked]))
    return ranked


def _scan(project, path, check):
    files = {}
    versions = {}
    scanned = used = 0
    limited = project.limited
    for rel in project._within(path):
        size = project.files[rel][2]
        if used + size > MAX_SEARCH_BYTES or scanned >= MAX_SEARCH_FILES:
            limited = True
            break
        if scanned % 32 == 0:
            check()
        scanned += 1
        used += size
        try:
            text = project._text(rel)
        except TaskFailure:
            continue
        files[rel] = text.splitlines()
        versions[rel] = text_version(text)
    return files, versions, scanned, limited


def _sync(db, files, versions, full, check):
    db.executescript(SCHEMA)
    previous = dict(db.execute("SELECT path,version FROM files"))
    changed = {path for path in versions if previous.get(path) != versions[path]}
    removed = previous.keys() - versions.keys() if full else set()
    with db:
        db.execute("INSERT OR IGNORE INTO metadata VALUES('index_version',?)", (VERSION,))
        db.executemany("INSERT INTO allowed VALUES(?)", ((path,) for path in versions))
        for pos, path in enumerate(sorted(changed)):
            if pos % 16 == 0:
                check()
            _sync_file(db, path, files[path], versions[path])
        for path in removed:
            _sync_file(db, path, [], "")
            db.execute("DELETE FROM files WHERE path=?", (path,))
        if db.execute("SELECT count(*) FROM chunks JOIN allowed USING(path)").fetchone()[0] > MAX_CHUNKS:
            raise OverflowError
    return len(changed) + len(removed)


class SearchIndex:
    def __init__(self, folder: Path, *, model_dir=None, encoder=None):
        self.folder = folder / VERSION
        self.vectors = Vectors(self.folder / "vectors", model_dir, encoder)
        self.lock = threading.Lock()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            self.vectors.close()

    def search(self, project: LocalProject, query: str, path=None, *, mode="hybrid", check=lambda: None):
        with self.lock:
            if self.closed:
                raise Stopped
            check()
            workspace = text_version(str(project.root))
            index = self.folder / (workspace + ".sqlite3")
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                for attempt in range(2):
                    try:
                        with closing(sqlite3.connect(index)) as db:
                            db.row_factory = sqlite3.Row
                            return self._rank(db, workspace, project, path, query, mode, check)
                    except sqlite3.DatabaseError as exc:
                        if attempt or not any(s in str(exc) for s in ("malformed", "not a database")):
                            raise
                        # Quarantine only this disposable cache. Never modify a session database.
                        index.rename(index.with_suffix("." + uuid4().hex + ".broken"))
            except (OSError, sqlite3.Error, OverflowError):
                return dict(
                    project.find(query, path, with_version=True),
                    engine="exact",
                    warning="本地索引不可用，已改用精确搜索。",
                )

    def _rank(self, db, workspace, project, path, query, mode, check):
        files, versions, scanned, limited = _scan(project, path, check)
        full = not (limited or project.selection or path or project.excluded)
        updated = _sync(db, files, versions, full, check)
        rows = {
            r["id"]: r
            for r in db.execute("""
            SELECT chunks.* FROM chunks JOIN allowed USING(path) ORDER BY path,start
        """)
        }

        def body(row):
            return "\n".join(files[row["path"]][row["start"] - 1 : row["end"]])

        def document(row):
            return passage(row["path"], row["symbol"], body(row))

        lexical = _bm25(db, query) if mode != "vector" else []
        semantic = []
        warning = None
        engine = mode
        embedded = 0
        if rows and mode != "bm25" and any(tokens(query)):
            try:
                if len(rows) > VECTOR_LIMIT:
                    raise OverflowError
                semantic, model, embedded = self.vectors.rank(
                    workspace, rows.values(), document, query, CANDIDATES, check, full
                )
                with db:
                    db.execute(
                        "INSERT INTO metadata VALUES('embedding_version',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value<>excluded.value",
                        (model,),
                    )
            except Stopped:
                raise
            except Exception:
                # ONNX, native libraries and the local vector store can fail independently.
                # Never expose exception text (absolute paths, model configuration) to a provider.
                engine = "bm25"
                warning = (
                    "片段数超出向量预算，已使用关键词检索。"
                    if len(rows) > VECTOR_LIMIT
                    else "本机向量检索不可用，已使用关键词检索。"
                )
                if mode == "vector":
                    lexical = _bm25(db, query)

        ranked = _rrf(lexical, semantic)
        if mode == "hybrid" and TEST_QUERY.search(query):
            ranked = _with_tests(ranked, rows, body)
        elif mode == "hybrid" and re.search(
            r"谁|如何|流程|调用|入口|哪里|追踪|\b(?:where|how|calls?|flow)\b", query, re.I
        ):
            ranked = _with_calls(ranked, rows, body)
        check()
        matches, seen, valid = [], set(), {}
        for key in ranked:
            row = rows[key]
            rel = row["path"]
            if row["digest"] in seen:
                continue
            seen.add(row["digest"])
            if rel not in valid:
                try:
                    valid[rel] = text_version(project._text(rel)) == versions[rel]
                except TaskFailure:
                    valid[rel] = False
            if not valid[rel]:
                limited = True
                continue
            matches.append(
                dict(
                    path=rel, symbol=row["symbol"], start=row["start"], end=row["end"], version=versions[rel]
                )
            )
            if len(matches) == TOP:
                break
        return dict(
            matches=matches,
            engine=engine,
            warning=warning,
            scanned=scanned,
            skipped=scanned - len(files) + sum(not ok for ok in valid.values()),
            limited=limited,
            updated=updated,
            embedded=embedded,
            chunks=len(rows),
        )
