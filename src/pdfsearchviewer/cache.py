from __future__ import annotations

import gzip
import json
import sqlite3
from pathlib import Path
from typing import Any

from .batch import BatchSession, batch_session_from_json
from .models import (
    CharInfo,
    DocumentIndex,
    Hit,
    NormalizeOptions,
    RegionScope,
    SearchQuery,
    SpanInfo,
    StyleFilter,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    fingerprint TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    indexed_at REAL NOT NULL,
    index_blob BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    name TEXT,
    pattern TEXT NOT NULL,
    query_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    batch_json TEXT,
    source_json TEXT,
    FOREIGN KEY (fingerprint) REFERENCES documents(fingerprint)
);

CREATE TABLE IF NOT EXISTS hits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    search_id INTEGER NOT NULL,
    hit_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    bbox_json TEXT NOT NULL,
    highlight_boxes_json TEXT,
    page_end INTEGER,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    font TEXT NOT NULL,
    size REAL NOT NULL,
    color INTEGER NOT NULL,
    fonts_json TEXT,
    sizes_json TEXT,
    colors_json TEXT,
    reviewed INTEGER,
    mark_note TEXT,
    FOREIGN KEY (search_id) REFERENCES searches(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_searches_fp ON searches(fingerprint);
CREATE INDEX IF NOT EXISTS idx_hits_search ON hits(search_id);
"""


def _default_db_path() -> Path:
    base = Path.home() / ".pdfsearchviewer"
    base.mkdir(parents=True, exist_ok=True)
    return base / "cache.sqlite3"


class IndexCache:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else _default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        cols = {row[1] for row in self._conn.execute("PRAGMA table_info(searches)")}
        if cols and "batch_json" not in cols:
            self._conn.execute("ALTER TABLE searches ADD COLUMN batch_json TEXT")
        if cols and "source_json" not in cols:
            self._conn.execute("ALTER TABLE searches ADD COLUMN source_json TEXT")
        hit_cols = {row[1] for row in self._conn.execute("PRAGMA table_info(hits)")}
        if hit_cols and "highlight_boxes_json" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN highlight_boxes_json TEXT")
        if hit_cols and "page_end" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN page_end INTEGER")
        if hit_cols and "fonts_json" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN fonts_json TEXT")
        if hit_cols and "sizes_json" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN sizes_json TEXT")
        if hit_cols and "colors_json" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN colors_json TEXT")
        if hit_cols and "mark_note" not in hit_cols:
            self._conn.execute("ALTER TABLE hits ADD COLUMN mark_note TEXT")
            # 旧的「正确 / 有误」保留为标记信息，避免已复核的命中变成未标记。
            self._conn.execute(
                """
                UPDATE hits
                SET mark_note = CASE reviewed
                    WHEN 1 THEN '正确'
                    WHEN 0 THEN '有误'
                    ELSE ''
                END
                WHERE reviewed IS NOT NULL
                """
            )

    def close(self) -> None:
        self._conn.close()

    def get_index(self, fingerprint: str) -> DocumentIndex | None:
        row = self._conn.execute(
            "SELECT index_blob FROM documents WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()
        if not row:
            return None
        return _deserialize_index(row["index_blob"])

    def put_index(self, index: DocumentIndex) -> None:
        import time

        blob = _serialize_index(index)
        self._conn.execute(
            """
            INSERT INTO documents (fingerprint, path, page_count, indexed_at, index_blob)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(fingerprint) DO UPDATE SET
                path=excluded.path,
                page_count=excluded.page_count,
                indexed_at=excluded.indexed_at,
                index_blob=excluded.index_blob
            """,
            (index.fingerprint, index.path, index.page_count, time.time(), blob),
        )
        self._conn.commit()

    def save_search(
        self,
        fingerprint: str,
        query: SearchQuery,
        hits: list[Hit],
        name: str | None = None,
        batch_json: str | None = None,
        source_json: str | None = None,
    ) -> int:
        import time

        qj = _query_to_json(query)
        cur = self._conn.execute(
            """
            INSERT INTO searches (
                fingerprint, name, pattern, query_json, created_at, batch_json,
                source_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fingerprint,
                name,
                query.pattern,
                qj,
                time.time(),
                batch_json,
                source_json,
            ),
        )
        search_id = int(cur.lastrowid)
        for h in hits:
            self._conn.execute(
                """
                INSERT INTO hits (
                    search_id, hit_id, page, text, normalized_text, bbox_json,
                    highlight_boxes_json, page_end, char_start, char_end, font, size,
                    color, fonts_json, sizes_json, colors_json, reviewed, mark_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    search_id,
                    h.hit_id,
                    h.page,
                    h.text,
                    h.normalized_text,
                    json.dumps(list(h.bbox)),
                    json.dumps([list(box) for box in h.highlight_boxes]),
                    h.last_page,
                    h.char_start,
                    h.char_end,
                    h.font,
                    h.size,
                    h.color,
                    json.dumps(h.fonts),
                    json.dumps(h.sizes),
                    json.dumps(h.colors),
                    None if h.mark is None else 1,
                    h.mark,
                ),
            )
        self._conn.commit()
        return search_id

    def list_searches(self, fingerprint: str | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT searches.id, searches.fingerprint, searches.name, searches.pattern,
                   searches.created_at, searches.source_json,
                   documents.path AS document_path,
                   (SELECT COUNT(*) FROM hits WHERE search_id = searches.id) AS hit_count
            FROM searches
            LEFT JOIN documents ON documents.fingerprint = searches.fingerprint
        """
        if fingerprint is None:
            rows = self._conn.execute(
                sql + " ORDER BY searches.created_at DESC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                sql + " WHERE searches.fingerprint = ? ORDER BY searches.created_at DESC",
                (fingerprint,),
            ).fetchall()
        return [dict(r) for r in rows]

    def load_search(self, search_id: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            """
            SELECT searches.id, searches.fingerprint, searches.name, searches.pattern,
                   searches.source_json, documents.path AS document_path
            FROM searches
            LEFT JOIN documents ON documents.fingerprint = searches.fingerprint
            WHERE searches.id = ?
            """,
            (search_id,),
        ).fetchone()
        return dict(row) if row else None

    def load_hits(self, search_id: int) -> list[Hit]:
        rows = self._conn.execute(
            "SELECT * FROM hits WHERE search_id = ? ORDER BY hit_id",
            (search_id,),
        ).fetchall()
        hits: list[Hit] = []
        keys = set(rows[0].keys()) if rows else set()
        for r in rows:
            boxes: list[tuple[float, float, float, float]] = []
            if "highlight_boxes_json" in keys and r["highlight_boxes_json"]:
                raw_boxes = json.loads(r["highlight_boxes_json"])
                boxes = [tuple(box) for box in raw_boxes]  # type: ignore[misc]
            page_end = r["page_end"] if "page_end" in keys else None
            hits.append(
                Hit(
                    hit_id=r["hit_id"],
                    page=r["page"],
                    text=r["text"],
                    normalized_text=r["normalized_text"],
                    bbox=tuple(json.loads(r["bbox_json"])),  # type: ignore[arg-type]
                    char_start=r["char_start"],
                    char_end=r["char_end"],
                    font=r["font"],
                    size=r["size"],
                    color=r["color"],
                    mark=r["mark_note"],
                    highlight_boxes=boxes,
                    page_end=None if page_end is None else int(page_end),
                    fonts=_json_str_list(r["fonts_json"] if "fonts_json" in keys else None),
                    sizes=_json_float_list(r["sizes_json"] if "sizes_json" in keys else None),
                    colors=_json_int_list(r["colors_json"] if "colors_json" in keys else None),
                )
            )
        return hits

    def load_batch(self, search_id: int) -> BatchSession | None:
        row = self._conn.execute(
            "SELECT batch_json FROM searches WHERE id = ?",
            (search_id,),
        ).fetchone()
        if not row or not row["batch_json"]:
            return None
        try:
            return batch_session_from_json(row["batch_json"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return None

    def update_hit_mark(self, search_id: int, hit_id: int, mark: str | None) -> None:
        self._conn.execute(
            """
            UPDATE hits SET mark_note = ?, reviewed = ?
            WHERE search_id = ? AND hit_id = ?
            """,
            (mark, None if mark is None else 1, search_id, hit_id),
        )
        self._conn.commit()

    def load_query(self, search_id: int) -> SearchQuery | None:
        row = self._conn.execute(
            "SELECT query_json FROM searches WHERE id = ?", (search_id,)
        ).fetchone()
        if not row:
            return None
        try:
            return _query_from_json(row["query_json"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return None


def _json_list(raw: object) -> list:
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _json_str_list(raw: object) -> list[str]:
    return [str(item) for item in _json_list(raw)]


def _json_float_list(raw: object) -> list[float]:
    out: list[float] = []
    for item in _json_list(raw):
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            continue
    return out


def _json_int_list(raw: object) -> list[int]:
    out: list[int] = []
    for item in _json_list(raw):
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _serialize_index(index: DocumentIndex) -> bytes:
    payload = {
        "path": index.path,
        "fingerprint": index.fingerprint,
        "page_count": index.page_count,
        "page_sizes": index.page_sizes,
        "raw_text": index.raw_text,
        "stream_map": index.stream_map,
        "chars": [
            {
                "text": c.text,
                "font": c.font,
                "size": c.size,
                "color": c.color,
                "bbox": list(c.bbox),
                "page": c.page,
                "block": c.block,
                "line": c.line,
                "span": c.span,
                "char_index": c.char_index,
            }
            for c in index.chars
        ],
        "spans": [
            {
                "text": s.text,
                "font": s.font,
                "size": s.size,
                "color": s.color,
                "bbox": list(s.bbox),
                "page": s.page,
                "block": s.block,
                "line": s.line,
                "span": s.span,
                "char_start": s.char_start,
                "char_end": s.char_end,
            }
            for s in index.spans
        ],
    }
    return gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"), compresslevel=6)


def _deserialize_index(blob: bytes) -> DocumentIndex:
    payload = json.loads(gzip.decompress(blob).decode("utf-8"))
    chars = [
        CharInfo(
            text=c["text"],
            font=c["font"],
            size=c["size"],
            color=c["color"],
            bbox=tuple(c["bbox"]),  # type: ignore[arg-type]
            page=c["page"],
            block=c["block"],
            line=c["line"],
            span=c["span"],
            char_index=c["char_index"],
        )
        for c in payload["chars"]
    ]
    spans = [
        SpanInfo(
            text=s["text"],
            font=s["font"],
            size=s["size"],
            color=s["color"],
            bbox=tuple(s["bbox"]),  # type: ignore[arg-type]
            page=s["page"],
            block=s["block"],
            line=s["line"],
            span=s["span"],
            char_start=s["char_start"],
            char_end=s["char_end"],
        )
        for s in payload["spans"]
    ]
    return DocumentIndex(
        path=payload["path"],
        fingerprint=payload["fingerprint"],
        page_count=payload["page_count"],
        page_sizes=[tuple(ps) for ps in payload["page_sizes"]],  # type: ignore[misc]
        chars=chars,
        spans=spans,
        raw_text=payload["raw_text"],
        stream_map=payload["stream_map"],
    )


def _query_to_json(query: SearchQuery) -> str:
    return json.dumps(
        {
            "pattern": query.pattern,
            "is_regex": query.is_regex,
            "case_insensitive": query.case_insensitive,
            "dotall": query.dotall,
            "whole_word": query.whole_word,
            "normalize": {
                "strip_whitespace": query.normalize.strip_whitespace,
                "unify_digits": query.normalize.unify_digits,
                "unify_dashes": query.normalize.unify_dashes,
                "collapse_row_col_breaks": query.normalize.collapse_row_col_breaks,
                "collapse_single_newlines": query.normalize.collapse_single_newlines,
                "ignore_page_breaks": query.normalize.ignore_page_breaks,
            },
            "style": {
                "fonts": query.style.fonts,
                "size_min": query.style.size_min,
                "size_max": query.style.size_max,
                "size_tolerance": query.style.size_tolerance,
                "colors": query.style.colors,
                "region": list(query.style.region) if query.style.region else None,
                "region_left": (
                    list(query.style.region_left) if query.style.region_left else None
                ),
                "region_right": (
                    list(query.style.region_right) if query.style.region_right else None
                ),
                "region_scope": query.style.region_scope.value,
                "page_offset": query.style.page_offset,
            },
            "page_from": query.page_from,
            "page_to": query.page_to,
        },
        ensure_ascii=False,
    )


def _query_from_json(s: str) -> SearchQuery:
    d = json.loads(s)
    n = d.get("normalize", {})
    st = d.get("style", {})
    region = st.get("region")
    region_left = st.get("region_left")
    region_right = st.get("region_right")
    try:
        region_scope = RegionScope(st.get("region_scope", "global"))
    except ValueError:
        region_scope = RegionScope.GLOBAL
    return SearchQuery(
        pattern=d["pattern"],
        is_regex=d.get("is_regex", True),
        case_insensitive=d.get("case_insensitive", False),
        dotall=d.get("dotall", False),
        whole_word=d.get("whole_word", False),
        normalize=NormalizeOptions(
            strip_whitespace=n.get("strip_whitespace", False),
            unify_digits=n.get("unify_digits", False),
            unify_dashes=n.get("unify_dashes", False),
            collapse_row_col_breaks=n.get("collapse_row_col_breaks", True),
            collapse_single_newlines=n.get("collapse_single_newlines", False)
            or d.get("dotall", False),
            ignore_page_breaks=n.get("ignore_page_breaks", False),
        ),
        style=StyleFilter(
            fonts=st.get("fonts", []),
            size_min=st.get("size_min"),
            size_max=st.get("size_max"),
            size_tolerance=st.get("size_tolerance", 0.1),
            colors=st.get("colors", []),
            region=tuple(region) if region else None,  # type: ignore[arg-type]
            region_left=tuple(region_left) if region_left else None,  # type: ignore[arg-type]
            region_right=tuple(region_right) if region_right else None,  # type: ignore[arg-type]
            region_scope=region_scope,
            page_offset=int(st.get("page_offset", 0) or 0),
        ),
        page_from=d.get("page_from"),
        page_to=d.get("page_to"),
    )
