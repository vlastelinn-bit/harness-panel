# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "mcp>=1.0.0",
# ]
# ///
"""Local SQLite + FTS5 long-term context memory MCP server.

Designed for cheap, durable, token-efficient context storage across sessions.
Database path defaults to ~/.gemini/memory/context.db (override via CONTEXT_MEMORY_DB).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

DEFAULT_DB_PATH = Path.home() / ".gemini" / "memory" / "context.db"
DB_PATH = Path(os.environ.get("CONTEXT_MEMORY_DB", str(DEFAULT_DB_PATH))).expanduser()

mcp = MCPServer(
    "context-memory",
    instructions=(
        "Local SQLite + FTS5 long-term memory for storing compact project facts, "
        "architecture decisions, environment setup, and user preferences across sessions. "
        "Prefer memory_list or memory_search with small limits to minimize token usage."
    ),
)


_SCHEMA_READY = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect() -> sqlite3.Connection:
    global _SCHEMA_READY
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    if not _SCHEMA_READY:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        _init_schema(conn)
        _SCHEMA_READY = True
    return conn


def _connect_ro() -> sqlite3.Connection:
    if not DB_PATH.exists():
        return _connect()
    uri = f"file:{DB_PATH.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL DEFAULT 'global',
            key TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'fact',
            tags TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(project, key)
        );

        CREATE INDEX IF NOT EXISTS idx_memories_project_cat
            ON memories(project, category, importance DESC, updated_at DESC);

        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            key,
            project,
            category,
            tags,
            content,
            content='memories',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, key, project, category, tags, content)
            VALUES (new.id, new.key, new.project, new.category, new.tags, new.content);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, project, category, tags, content)
            VALUES ('delete', old.id, old.key, old.project, old.category, old.tags, old.content);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, project, category, tags, content)
            VALUES ('delete', old.id, old.key, old.project, old.category, old.tags, old.content);
            INSERT INTO memories_fts(rowid, key, project, category, tags, content)
            VALUES (new.id, new.key, new.project, new.category, new.tags, new.content);
        END;
        """
    )


def _norm(value: str, default: str = "") -> str:
    cleaned = (value or "").strip().lower()
    return cleaned if cleaned else default


def _build_fts_queries(query: str) -> list[str]:
    tokens = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    if not tokens:
        return []
    safe_tokens = [t.replace('"', "") for t in tokens if t]
    if not safe_tokens:
        return []
    queries: list[str] = []
    # Exact prefix AND query first (highest precision)
    queries.append(" AND ".join(f'"{t}"*' for t in safe_tokens))
    # Fallback OR query when multiple words don't all appear in one record
    if len(safe_tokens) > 1:
        queries.append(" OR ".join(f'"{t}"*' for t in safe_tokens))
    return queries


@mcp.tool()
def memory_save(
    key: str,
    content: str,
    project: str = "global",
    category: str = "fact",
    tags: str = "",
    importance: int = 3,
) -> str:
    """Save or update a concise long-term memory entry.

    Args:
        key: Short unique slug within the project (e.g. 'stack-overview', 'user-prefs').
        content: Concise factual note, decision, or summary (avoid raw dumps).
        project: Project name or 'global' for cross-project knowledge.
        category: Category such as 'fact', 'decision', 'preference', 'env', 'todo', 'summary'.
        tags: Optional comma-separated keywords for filtering/search.
        importance: Priority from 1 (low) to 5 (critical).
    """
    clean_key = (key or "").strip()
    clean_content = (content or "").strip()
    if not clean_key:
        return json.dumps({"ok": False, "error": "key must not be empty"}, ensure_ascii=False)
    if not clean_content:
        return json.dumps({"ok": False, "error": "content must not be empty"}, ensure_ascii=False)

    proj = _norm(project, "global")
    cat = _norm(category, "fact")
    imp = max(1, min(5, int(importance)))
    clean_tags = ", ".join(t.strip().lower() for t in (tags or "").split(",") if t.strip())
    now = _utc_now()

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO memories (project, key, category, tags, content, importance, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project, key) DO UPDATE SET
                category = excluded.category,
                tags = excluded.tags,
                content = excluded.content,
                importance = excluded.importance,
                updated_at = excluded.updated_at
            """,
            (proj, clean_key, cat, clean_tags, clean_content, imp, now, now),
        )

    return json.dumps(
        {
            "ok": True,
            "project": proj,
            "key": clean_key,
            "category": cat,
            "importance": imp,
            "chars": len(clean_content),
            "updated_at": now,
        },
        ensure_ascii=False,
    )


@mcp.tool()
def memory_search(
    query: str,
    project: str = "",
    category: str = "",
    limit: int = 8,
) -> str:
    """Search stored memories using SQLite FTS5 BM25 ranking with LIKE fallback.

    Args:
        query: Search terms (Russian or English supported).
        project: Optional project filter (empty searches all projects).
        category: Optional category filter.
        limit: Max number of entries to return (1-30, default 8).
    """
    q = (query or "").strip()
    if not q:
        return memory_list(project=project, category=category, limit=limit)

    proj = _norm(project)
    cat = _norm(category)
    lim = max(1, min(30, int(limit)))

    rows: list[sqlite3.Row] = []
    with _connect_ro() as conn:
        filters: list[str] = []
        filter_params: list[Any] = []
        if proj:
            filters.append("m.project = ?")
            filter_params.append(proj)
        if cat:
            filters.append("m.category = ?")
            filter_params.append(cat)
        where_extra = (" AND " + " AND ".join(filters)) if filters else ""

        for fts_q in _build_fts_queries(q):
            try:
                sql = f"""
                    SELECT m.project, m.key, m.category, m.tags, m.importance, m.updated_at, m.content,
                           bm25(memories_fts) AS rank
                    FROM memories_fts
                    JOIN memories m ON m.id = memories_fts.rowid
                    WHERE memories_fts MATCH ? {where_extra}
                    ORDER BY rank ASC, m.importance DESC, m.updated_at DESC
                    LIMIT ?
                """
                rows = conn.execute(sql, [fts_q, *filter_params, lim]).fetchall()
                if rows:
                    break
            except sqlite3.OperationalError:
                continue

        if not rows:
            like = f"%{q}%"
            sql = f"""
                SELECT m.project, m.key, m.category, m.tags, m.importance, m.updated_at, m.content
                FROM memories m
                WHERE (m.key LIKE ? OR m.tags LIKE ? OR m.content LIKE ?) {where_extra}
                ORDER BY m.importance DESC, m.updated_at DESC
                LIMIT ?
            """
            rows = conn.execute(sql, [like, like, like, *filter_params, lim]).fetchall()

    results = [
        {
            "project": r["project"],
            "key": r["key"],
            "category": r["category"],
            "importance": r["importance"],
            "tags": r["tags"],
            "updated_at": r["updated_at"],
            "content": r["content"],
        }
        for r in rows
    ]
    return json.dumps({"count": len(results), "results": results}, ensure_ascii=False)


@mcp.tool()
def memory_list(
    project: str = "",
    category: str = "",
    limit: int = 25,
) -> str:
    """List a compact index of stored memories (keys + 120-char previews) to save tokens.

    Args:
        project: Optional project filter.
        category: Optional category filter.
        limit: Max entries (1-100, default 25).
    """
    proj = _norm(project)
    cat = _norm(category)
    lim = max(1, min(100, int(limit)))

    filters: list[str] = []
    params: list[Any] = []
    if proj:
        filters.append("project = ?")
        params.append(proj)
    if cat:
        filters.append("category = ?")
        params.append(cat)
    where_clause = ("WHERE " + " AND ".join(filters)) if filters else ""

    with _connect_ro() as conn:
        rows = conn.execute(
            f"""
            SELECT project, key, category, importance, tags, updated_at,
                   substr(content, 1, 120) AS preview, length(content) AS chars
            FROM memories
            {where_clause}
            ORDER BY importance DESC, updated_at DESC
            LIMIT ?
            """,
            [*params, lim],
        ).fetchall()

    items = [
        {
            "project": r["project"],
            "key": r["key"],
            "category": r["category"],
            "importance": r["importance"],
            "tags": r["tags"],
            "updated_at": r["updated_at"],
            "preview": r["preview"] + ("..." if r["chars"] > 120 else ""),
        }
        for r in rows
    ]
    return json.dumps({"count": len(items), "items": items}, ensure_ascii=False)


@mcp.tool()
def memory_get(key: str, project: str = "global") -> str:
    """Fetch the full content of one memory entry by (project, key)."""
    clean_key = (key or "").strip()
    proj = _norm(project, "global")
    with _connect_ro() as conn:
        row = conn.execute(
            """
            SELECT project, key, category, tags, importance, created_at, updated_at, content
            FROM memories
            WHERE project = ? AND key = ?
            """,
            (proj, clean_key),
        ).fetchone()

    if not row:
        return json.dumps({"found": False, "project": proj, "key": clean_key}, ensure_ascii=False)
    return json.dumps({"found": True, **dict(row)}, ensure_ascii=False)


@mcp.tool()
def memory_delete(key: str, project: str = "global") -> str:
    """Delete an obsolete memory entry by (project, key)."""
    clean_key = (key or "").strip()
    proj = _norm(project, "global")
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM memories WHERE project = ? AND key = ?",
            (proj, clean_key),
        )
    return json.dumps(
        {"deleted": cur.rowcount > 0, "project": proj, "key": clean_key},
        ensure_ascii=False,
    )


@mcp.tool()
def memory_stats() -> str:
    """Return database path, size in KB, and counts by project and category."""
    with _connect_ro() as conn:
        total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        by_project = {
            r["project"]: r["cnt"]
            for r in conn.execute(
                "SELECT project, COUNT(*) AS cnt FROM memories GROUP BY project ORDER BY cnt DESC"
            ).fetchall()
        }
        by_category = {
            r["category"]: r["cnt"]
            for r in conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM memories GROUP BY category ORDER BY cnt DESC"
            ).fetchall()
        }
    size_kb = round(DB_PATH.stat().st_size / 1024, 1) if DB_PATH.exists() else 0.0
    return json.dumps(
        {
            "db_path": str(DB_PATH),
            "size_kb": size_kb,
            "total_entries": total,
            "by_project": by_project,
            "by_category": by_category,
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
