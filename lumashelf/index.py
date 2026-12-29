"""SQLite stores one row per file and one float32 vector per passage/image."""

import os
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np

from . import content, models
from .glossary import expand


def database(home=None):
    home = Path(home or os.getenv("LUMA_HOME", "~/.lumashelf")).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(home / "shelf.db", timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS items(
      id INTEGER PRIMARY KEY, path TEXT UNIQUE, kind TEXT, title TEXT,
      stamp TEXT, encoder TEXT);
    CREATE TABLE IF NOT EXISTS parts(
      item INTEGER REFERENCES items(id) ON DELETE CASCADE, page INTEGER,
      body TEXT, vec BLOB);
    CREATE INDEX IF NOT EXISTS owner ON parts(item);
    CREATE TABLE IF NOT EXISTS moves(
      seq INTEGER PRIMARY KEY, batch TEXT, src TEXT, dest TEXT, digest TEXT,
      state TEXT, category TEXT);
    """)
    return db


def stamp(p):
    s = p.stat()
    return f"{s.st_size}:{s.st_mtime_ns}"


def encoder(kind):
    return models.TEXT if kind == "paper" else models.VISION


def store(db, p, kind, title, version, chunks, vectors):
    if version != stamp(p):
        raise ValueError(f"索引期间文件发生变化 {p}")
    with db:
        db.execute("DELETE FROM items WHERE path=?", (str(p),))
        ident = db.execute(
            "INSERT INTO items(path,kind,title,stamp,encoder) VALUES(?,?,?,?,?)",
            (str(p), kind, title, version, encoder(kind)),
        ).lastrowid
        db.executemany(
            "INSERT INTO parts VALUES(?,?,?,?)",
            (
                (ident, page, body, vec.astype("<f4").tobytes())
                for (page, body), vec in zip(chunks, vectors, strict=True)
            ),
        )


def index_files(db, paths, kind):
    stats = {"indexed": 0, "skipped": 0, "errors": []}
    queue = []

    def flush():
        if not queue:
            return
        vs = models.visual_vectors([r[2] for r in queue], images=True)
        for (p, version, _), v in zip(queue, vs, strict=True):
            store(db, p, kind, p.name, version, [(0, "")], [v])
            stats["indexed"] += 1
        queue.clear()

    for p in paths:
        try:
            version = stamp(p)
            if db.execute(
                "SELECT 1 FROM items WHERE path=? AND stamp=? AND encoder=?",
                (str(p), version, encoder(kind)),
            ).fetchone():
                stats["skipped"] += 1
                continue
            if kind == "image":
                queue.append((p, version, content.image(p)))
            else:
                parts = list(content.passages(p))
                if not parts:
                    raise ValueError("没有可提取的文字，请先 OCR")
        except (OSError, ValueError, RuntimeError) as exc:
            stats["errors"].append({"path": str(p), "error": str(exc)})
            continue
        if kind == "image":
            if len(queue) >= 8:
                flush()
        else:
            title = parts[0][0]
            print(f"索引 {p.name} · {len(parts)} 段", file=sys.stderr, flush=True)
            vectors = models.text_vectors(
                [f"{title} — {body}" for _, _, body in parts], "passage"
            )
            store(
                db,
                p,
                kind,
                title,
                version,
                [(page, body) for _, page, body in parts],
                vectors,
            )
            stats["indexed"] += 1
    flush()
    return stats


def inventory(db):
    rows = []
    for r in db.execute(
        "SELECT items.*,count(parts.item) as chunks FROM items JOIN parts ON items.id=parts.item GROUP BY items.id ORDER BY path"
    ):
        try:
            valid = stamp(Path(r["path"])) == r["stamp"] and r["encoder"] == encoder(r["kind"])
        except OSError:
            valid = False
        rows.append(dict(r, active=valid))
    return rows


def terms(text):
    tokens = re.findall(r"[a-z0-9]+(?:[.+-][a-z0-9]+)*|[\u4e00-\u9fff]+", text.lower())
    result = set()
    for t in tokens:
        if t[0].isascii():
            if len(t) > 1 and t not in {
                "the",
                "what",
                "how",
                "does",
                "an",
                "of",
                "and",
                "to",
                "for",
                "is",
                "in",
                "with",
                "are",
                "on",
                "can",
                "by",
                "from",
            }:
                result.add(t)
        else:
            result.update(t[i : i + 2] for i in range(len(t) - 1))
    return result


def lexical(query, text):
    if not query:
        return 0
    return len(query & terms(text)) / len(query)


def bibliography(text):
    """Detect reference lists without dropping entire pages or appendices."""
    return (
        len(re.findall(r"\[(?:[0-9]{1,3})\]", text)) >= 4
        and len(re.findall(r"\b(?:19|20)\d{2}\b", text)) >= 3
    ) or (len(re.findall(r"\b(?:19|20)\d{2}\b", text)) >= 5 and text.count(",") >= 12)


def excerpt(text, keywords, limit=410):
    if len(text) <= limit:
        return text
    hits = [
        m.start() for word in keywords for m in [re.search(re.escape(word), text, re.I)] if m
    ]
    start = min(max(0, min(hits) - 110), len(text) - limit) if hits else 0
    return (
        ("…" if start else "")
        + text[start : start + limit]
        + ("…" if start + limit < len(text) else "")
    )


class Search:
    def __init__(self, db, kind):
        self.kind = kind
        items = {r["id"]: r for r in inventory(db) if r["active"] and r["kind"] == kind}
        self.rows = []
        vecs = []
        for r in db.execute(
            "SELECT parts.* FROM parts JOIN items ON items.id=parts.item WHERE kind=? ORDER BY parts.rowid",
            (kind,),
        ):
            if r["item"] in items:
                self.rows.append((items[r["item"]], r["page"], r["body"]))
                vecs.append(np.frombuffer(r["vec"], dtype="<f4"))
        if vecs:
            self.mat = np.stack(vecs)

    def query(self, q, k=5, mode="hybrid", vector=None):
        if not q.strip() or k <= 0:
            raise ValueError("查询不能为空，k 必须为正数")
        if not self.rows:
            return []
        paper = self.kind == "paper"
        keys = terms(q)
        hints = terms(expand(q)) if paper and mode == "hybrid" else set()
        if mode == "lexical" and paper:
            scores = np.zeros(len(self.rows))
        else:
            if vector is None:
                vector = (models.text_vectors if paper else models.image_queries)([q])[0]
            scores = self.mat @ vector
        best = {}
        title_hits = {}
        title_hints = {}
        for (item, page, body), s in zip(self.rows, scores, strict=True):
            i = item["id"]
            score = float(s)
            if paper and mode != "dense":
                if i not in title_hits:
                    title_hits[i] = lexical(keys, item["title"])
                    title_hints[i] = lexical(hints, item["title"])
                matches = terms(body)
                overlap = len(keys & matches) / max(1, len(keys))
                # Small exact-term bonus keeps unfamiliar model names searchable.
                if mode == "lexical":
                    score = 0.6 * overlap + 0.4 * title_hits[i]
                else:
                    score += (
                        0.050 * title_hints[i]
                        + 0.065 * len(hints & matches) / max(1, len(hints))
                        + 0.035 * title_hits[i]
                        + 0.024 * overlap
                        + (0.009 if page == 1 else 0)
                        - (0.04 if bibliography(body) else 0)
                    )
            if i not in best or score > best[i]["score"]:
                row = dict(id=i, path=item["path"], title=item["title"], score=score)
                if paper:
                    row.update(page=page, snippet=excerpt(body, keys | hints))
                best[i] = row
        return sorted(
            best.values(), key=lambda x: (-x["score"], Path(x["path"]).name, x["path"])
        )[:k]
