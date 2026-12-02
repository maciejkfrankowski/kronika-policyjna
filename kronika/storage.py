"""Przechowywanie komunikatów w SQLite + eksport do JSON."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

from .models import Article

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    source_id        TEXT NOT NULL,
    article_id       TEXT NOT NULL,
    url              TEXT NOT NULL,
    title            TEXT NOT NULL,
    published        TEXT NOT NULL,          -- ISO 8601 (YYYY-MM-DD)
    lead             TEXT,
    body             TEXT,
    images           TEXT,                   -- JSON list
    videos           TEXT,                   -- JSON list
    category         TEXT,
    category_scores  TEXT,                   -- JSON dict
    locations        TEXT,                   -- JSON list
    classified_by    TEXT DEFAULT 'rules',   -- rules | llm
    event_place      TEXT,                   -- miejscowość zdarzenia (LLM)
    scraped_at       TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (source_id, article_id)
);
CREATE INDEX IF NOT EXISTS ix_articles_published ON articles(published);
CREATE INDEX IF NOT EXISTS ix_articles_category ON articles(category);
"""

_JSON_COLS = ("images", "videos", "category_scores", "locations")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Dodaje kolumny z nowszych wersji do istniejącej bazy."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(articles)")}
        for name, ddl in (("classified_by", "TEXT DEFAULT 'rules'"), ("event_place", "TEXT"),
                          ("videos", "TEXT")):
            if name not in cols:
                self.conn.execute(f"ALTER TABLE articles ADD COLUMN {name} {ddl}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def upsert(self, a: Article) -> None:
        d = a.to_dict()
        for c in _JSON_COLS:
            d[c] = json.dumps(d[c], ensure_ascii=False)
        cols = list(d)
        self.conn.execute(
            f"INSERT INTO articles ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT(source_id, article_id) DO UPDATE SET "
            + ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("source_id", "article_id")),
            [d[c] for c in cols],
        )
        self.conn.commit()

    def last_scraped(self) -> str | None:
        """Czas ostatniego zapisu do bazy (UTC, 'YYYY-MM-DD HH:MM:SS')."""
        row = self.conn.execute("SELECT MAX(scraped_at) FROM articles").fetchone()
        return row[0] if row else None

    def known_ids(self, source_id: str) -> set[str]:
        rows = self.conn.execute("SELECT article_id FROM articles WHERE source_id=?", (source_id,))
        return {r[0] for r in rows}

    def query(
        self,
        source_id: str | None = None,
        start: date | None = None,
        source_ids: list[str] | None = None,
        end: date | None = None,
    ) -> list[Article]:
        sql, params = "SELECT * FROM articles WHERE 1=1", []
        if source_id:
            sql += " AND source_id=?"
            params.append(source_id)
        if source_ids:
            sql += f" AND source_id IN ({','.join('?' * len(source_ids))})"
            params.extend(source_ids)
        if start:
            sql += " AND published>=?"
            params.append(start.isoformat())
        if end:
            sql += " AND published<=?"
            params.append(end.isoformat())
        sql += " ORDER BY published DESC, CAST(article_id AS INTEGER) DESC"
        out = []
        for r in self.conn.execute(sql, params):
            d = dict(r)
            d.pop("scraped_at", None)
            for c in _JSON_COLS:
                d[c] = json.loads(d[c]) if d[c] else ([] if c != "category_scores" else {})
            out.append(Article.from_dict(d))
        return out


def export_json(articles: list[Article], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([a.to_dict() for a in articles], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
