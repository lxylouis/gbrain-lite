#!/usr/bin/env python3
"""gbrain-lite — SQLite FTS5 关键词知识引擎，兼容 gbrain 协议。

零外部依赖，纯 Python 标准库。遵循 gbrain 的知识模型：
  - Compiled Truth + Timeline 双区页面格式
  - 零 LLM 正则实体链接提取
  - people/companies/concepts/projects 类型化目录

数据文件: <data_dir>/brain.db (SQLite)
默认 data_dir: ./gbrain-data

用法:
  python3 gbrain_lite.py init [--data-dir PATH]
  python3 gbrain_lite.py search <query> [--limit N] [--data-dir PATH]
  python3 gbrain_lite.py get <slug> [--data-dir PATH]
  python3 gbrain_lite.py put <slug> --content TEXT [--data-dir PATH]
  python3 gbrain_lite.py list [--type TYPE] [--limit N] [--data-dir PATH]
  python3 gbrain_lite.py extract links [--data-dir PATH] [--dry-run]
  python3 gbrain_lite.py extract all [--data-dir PATH] [--dry-run]
  python3 gbrain_lite.py stats [--data-dir PATH]
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# ── gbrain 协议: 实体目录前缀 ──────────────────────────────
# 种子集合（gbrain 原版内置），随着使用会自动扩展
_SEED_ENTITY_DIRS = (
    "people", "companies", "meetings", "concepts",
    "projects", "sources", "media", "notes",
)


def _entity_dirs(conn) -> tuple[str, ...]:
    """从 DB 中读取所有已注册的实体目录前缀，运行时动态扩展。"""
    rows = conn.execute("SELECT name FROM entity_dirs ORDER BY name").fetchall()
    return tuple(r["name"] for r in rows)


def _build_entity_ref_re(dirs: tuple[str, ...]) -> re.Pattern:
    alt = "|".join(dirs)
    return re.compile(rf"\[([^\]]+)\]\((?:\.\./)*((?:{alt})/[^)\s]+?)(?:\.md)?\)")


def _build_wikilink_re(dirs: tuple[str, ...]) -> re.Pattern:
    alt = "|".join(dirs)
    return re.compile(rf"\[\[((?:{alt})/[^|\]#]+?)(?:#[^|\]]*?)?(?:\|([^\]]+?))?\]\]")


def _register_entity_dir(conn, name: str) -> None:
    conn.execute("INSERT OR IGNORE INTO entity_dirs (name) VALUES (?)", (name,))
    conn.commit()

# Timeline 分隔符
TIMELINE_SENTINEL = "<!-- timeline -->"

# ── 链接类型推断（从 gbrain 移植）──────────────────────────

LINK_TYPE_RULES = [
    # (from_dir, to_dir) → link_type
    (("people", "companies"), "works_at"),
    (("people", "people"), "knows"),
    (("people", "projects"), "works_on"),
    (("people", "concepts"), "interested_in"),
    (("companies", "people"), "employs"),
    (("companies", "companies"), "partnered_with"),
    (("companies", "projects"), "owns"),
    (("projects", "people"), "contributor"),
    (("projects", "companies"), "owned_by"),
    (("projects", "concepts"), "related_to"),
    (("concepts", "concepts"), "related_to"),
    (("notes", "people"), "mentions"),
    (("notes", "companies"), "mentions"),
    (("notes", "concepts"), "mentions"),
]

def infer_link_type(from_dir: str, to_dir: str) -> str:
    for (f, t), lt in LINK_TYPE_RULES:
        if f == from_dir and t == to_dir:
            return lt
    return "references"


# ── 数据库 ─────────────────────────────────────────────────

def _db_path(data_dir: str) -> str:
    return os.path.join(data_dir, "brain.db")


def _connect(data_dir: str) -> sqlite3.Connection:
    db_path = _db_path(data_dir)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(data_dir: str) -> None:
    os.makedirs(data_dir, exist_ok=True)
    conn = _connect(data_dir)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS entity_dirs (
            name TEXT PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS pages (
            slug TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'notes',
            tags TEXT NOT NULL DEFAULT '[]',
            compiled_truth TEXT NOT NULL DEFAULT '',
            timeline TEXT NOT NULL DEFAULT '',
            raw_markdown TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
            slug, title, compiled_truth, timeline,
            content=pages, content_rowid=rowid
        );
        CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
            INSERT INTO pages_fts(rowid, slug, title, compiled_truth, timeline)
            VALUES (new.rowid, new.slug, new.title, new.compiled_truth, new.timeline);
        END;
        CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
            INSERT INTO pages_fts(pages_fts, rowid, slug, title, compiled_truth, timeline)
            VALUES ('delete', old.rowid, old.slug, old.title, old.compiled_truth, old.timeline);
        END;
        CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
            INSERT INTO pages_fts(pages_fts, rowid, slug, title, compiled_truth, timeline)
            VALUES ('delete', old.rowid, old.slug, old.title, old.compiled_truth, old.timeline);
            INSERT INTO pages_fts(rowid, slug, title, compiled_truth, timeline)
            VALUES (new.rowid, new.slug, new.title, new.compiled_truth, new.timeline);
        END;
        CREATE TABLE IF NOT EXISTS links (
            from_slug TEXT NOT NULL,
            to_slug TEXT NOT NULL,
            link_type TEXT NOT NULL DEFAULT 'references',
            context TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (from_slug, to_slug, link_type)
        );
        CREATE INDEX IF NOT EXISTS idx_links_to ON links(to_slug);
    """)
    # 播种 gbrain 默认实体目录
    now = datetime.now(timezone.utc).isoformat()
    for d in _SEED_ENTITY_DIRS:
        conn.execute(
            "INSERT OR IGNORE INTO entity_dirs (name, created_at) VALUES (?, ?)",
            (d, now)
        )
    conn.commit()
    conn.close()


# ── Markdown 解析（gbrain 协议兼容）─────────────────────────

def parse_page(raw: str) -> dict:
    """解析 gbrain 格式的 markdown 页面，提取 frontmatter + compiled_truth + timeline。"""
    lines = raw.splitlines()
    fm: dict = {}
    body_start = 0

    if lines and lines[0].strip() == "---":
        end = 1
        while end < len(lines) and lines[end].strip() != "---":
            end += 1
        fm_text = "\n".join(lines[1:end])
        for line in fm_text.splitlines():
            line = line.strip()
            if ":" in line:
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip().strip("'\"")
                if val.startswith("[") and val.endswith("]"):
                    try:
                        val = json.loads(val)
                    except json.JSONDecodeError:
                        pass
                fm[key] = val
        body_start = end + 1

    body = "\n".join(lines[body_start:])

    # 在 timeline sentinel 处分割
    timeline = ""
    compiled_truth = body
    tl_idx = body.find(TIMELINE_SENTINEL)
    if tl_idx >= 0:
        compiled_truth = body[:tl_idx].strip()
        timeline = body[tl_idx + len(TIMELINE_SENTINEL):].strip()

    return {
        "title": fm.get("title", ""),
        "type": fm.get("type", "notes"),
        "tags": fm.get("tags", []) if isinstance(fm.get("tags"), list) else [],
        "slug": fm.get("slug", ""),
        "compiled_truth": compiled_truth,
        "timeline": timeline,
    }


def build_markdown(slug: str, title: str, page_type: str, tags: list,
                   compiled_truth: str, timeline: str) -> str:
    """将结构化数据序列化为 gbrain 兼容 markdown。"""
    parts = ["---"]
    parts.append(f"slug: {slug}")
    parts.append(f"title: {title}")
    parts.append(f"type: {page_type}")
    if tags:
        parts.append(f"tags: {json.dumps(tags, ensure_ascii=False)}")
    parts.append("---")
    parts.append("")
    parts.append(compiled_truth.strip())
    if timeline.strip():
        parts.append("")
        parts.append(TIMELINE_SENTINEL)
        parts.append("")
        parts.append(timeline.strip())
    return "\n".join(parts) + "\n"


def extract_links(slug: str, markdown: str, dirs: tuple[str, ...] | None = None) -> list[dict]:
    """从 markdown 内容中提取实体链接（零 LLM，纯正则）。

    dirs 是当前已知的实体目录前缀集合。传入 None 时使用种子集合。
    随着使用的积累，新的目录前缀会被自动注册，正则模式随之扩展。
    """
    if dirs is None:
        dirs = _SEED_ENTITY_DIRS
    entity_ref_re = _build_entity_ref_re(dirs)
    wikilink_re = _build_wikilink_re(dirs)

    results = []
    seen = set()

    for m in entity_ref_re.finditer(markdown):
        name = m.group(1).strip()
        target = m.group(2).strip().rstrip("/")
        key = (target, name)
        if key not in seen:
            seen.add(key)
            results.append({"name": name, "slug": target})

    for m in wikilink_re.finditer(markdown):
        target = m.group(1).strip().rstrip("/")
        name = m.group(2).strip() if m.group(2) else target.rsplit("/", 1)[-1]
        key = (target, name)
        if key not in seen:
            seen.add(key)
            results.append({"name": name, "slug": target})

    return results


# ── 命令行 ─────────────────────────────────────────────────

def cmd_init(args):
    data_dir = args.data_dir
    os.makedirs(data_dir, exist_ok=True)
    init_db(data_dir)
    print(json.dumps({"status": "ok", "data_dir": data_dir, "db": _db_path(data_dir)}))


def cmd_search(args):
    conn = _connect(args.data_dir)
    try:
        rows = conn.execute(
            "SELECT p.slug, p.title, p.type, p.tags, "
            "snippet(pages_fts, 2, '<b>', '</b>', '...', 40) AS snippet, "
            "p.updated_at "
            "FROM pages_fts f JOIN pages p ON f.rowid = p.rowid "
            "WHERE pages_fts MATCH ? ORDER BY rank LIMIT ?",
            (args.query, args.limit)
        ).fetchall()
        conn.close()
        results = [{
            "slug": r["slug"], "title": r["title"], "type": r["type"],
            "snippet": r["snippet"], "updated_at": r["updated_at"],
        } for r in rows]
        print(json.dumps(results, ensure_ascii=False))
    except sqlite3.OperationalError:
        conn.close()
        print(json.dumps([], ensure_ascii=False))


def cmd_get(args):
    conn = _connect(args.data_dir)
    row = conn.execute("SELECT * FROM pages WHERE slug = ?", (args.slug,)).fetchone()
    conn.close()
    if row is None:
        print(json.dumps({"error": "not_found", "slug": args.slug}))
        sys.exit(1)
    links_conn = _connect(args.data_dir)
    linked = _get_links(links_conn, args.slug)
    backlinked = _get_backlinks(links_conn, args.slug)
    links_conn.close()
    result = {
        "slug": row["slug"], "title": row["title"], "type": row["type"],
        "tags": json.loads(row["tags"]) if row["tags"] else [],
        "compiled_truth": row["compiled_truth"], "timeline": row["timeline"],
        "raw_markdown": row["raw_markdown"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "links": linked,
        "backlinks": backlinked,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _get_links(conn, slug: str) -> list[dict]:
    rows = conn.execute(
        "SELECT to_slug, link_type FROM links WHERE from_slug = ?", (slug,)
    ).fetchall()
    return [{"slug": r["to_slug"], "link_type": r["link_type"]} for r in rows]


def _get_backlinks(conn, slug: str) -> list[dict]:
    rows = conn.execute(
        "SELECT from_slug, link_type FROM links WHERE to_slug = ?", (slug,)
    ).fetchall()
    return [{"slug": r["from_slug"], "link_type": r["link_type"]} for r in rows]


def cmd_put(args):
    now = datetime.now(timezone.utc).isoformat()
    conn = _connect(args.data_dir)

    if args.content:
        raw = args.content
    elif args.file:
        raw = Path(args.file).read_text(encoding="utf-8")
    else:
        raw = sys.stdin.read()

    parsed = parse_page(raw)
    slug = args.slug
    title = parsed["title"] or slug.rsplit("/", 1)[-1].replace("-", " ").title()
    page_type = parsed["type"] or _slug_type(slug)
    tags = parsed["tags"]
    compiled_truth = parsed["compiled_truth"]
    timeline = parsed["timeline"]

    existing = conn.execute("SELECT slug FROM pages WHERE slug = ?", (slug,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE pages SET title=?, type=?, tags=?, compiled_truth=?, timeline=?, "
            "raw_markdown=?, updated_at=? WHERE slug=?",
            (title, page_type, json.dumps(tags, ensure_ascii=False),
             compiled_truth, timeline, raw, now, slug)
        )
    else:
        conn.execute(
            "INSERT INTO pages (slug, title, type, tags, compiled_truth, timeline, "
            "raw_markdown, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (slug, title, page_type, json.dumps(tags, ensure_ascii=False),
             compiled_truth, timeline, raw, now, now)
        )

    conn.commit()

    # 自动扩展实体目录: 只有 frontmatter 显式声明 type: 且非空、非 "notes" 才注册。
    # parse_page 在没有 type 字段时返回 "" —— 此时跳过注册。
    # 这防止了从 slug 前缀随意注册和 typo 污染。
    fm_type = parsed["type"]
    if fm_type and fm_type != "notes":
        _register_entity_dir(conn, fm_type)

    # 读取当前所有已知的实体目录，构建动态正则
    dirs = _entity_dirs(conn)

    # 自动提取并持久化链接
    links = extract_links(slug, raw, dirs)
    from_dir = slug.split("/")[0] if "/" in slug else "notes"
    for link in links:
        to_dir = link["slug"].split("/")[0]
        lt = infer_link_type(from_dir, to_dir)
        conn.execute(
            "INSERT OR IGNORE INTO links (from_slug, to_slug, link_type, context, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (slug, link["slug"], lt, link.get("context", ""), now)
        )
    conn.commit()
    conn.close()
    print(json.dumps({"status": "ok", "slug": slug, "links_extracted": len(links)}))


def _slug_type(slug: str) -> str:
    for d in _SEED_ENTITY_DIRS:
        if slug.startswith(d + "/"):
            return d
    return "notes"


def cmd_list(args):
    conn = _connect(args.data_dir)
    where = "WHERE 1=1"
    params: list = []
    if args.type:
        where += " AND type = ?"
        params.append(args.type)
    rows = conn.execute(
        f"SELECT slug, title, type, updated_at FROM pages {where} "
        f"ORDER BY updated_at DESC LIMIT ?",
        (*params, args.limit)
    ).fetchall()
    conn.close()
    results = [{"slug": r["slug"], "title": r["title"], "type": r["type"],
                "updated_at": r["updated_at"]} for r in rows]
    print(json.dumps(results, ensure_ascii=False))


def cmd_extract(args):
    conn = _connect(args.data_dir)
    dirs = _entity_dirs(conn)
    pages = conn.execute("SELECT slug, raw_markdown FROM pages").fetchall()
    total_links = 0
    now = datetime.now(timezone.utc).isoformat()

    for page in pages:
        slug = page["slug"]
        raw = page["raw_markdown"]
        links = extract_links(slug, raw, dirs)
        from_dir = slug.split("/")[0] if "/" in slug else "notes"
        for link in links:
            to_dir = link["slug"].split("/")[0]
            lt = infer_link_type(from_dir, to_dir)
            conn.execute(
                "INSERT OR IGNORE INTO links (from_slug, to_slug, link_type, context, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (slug, link["slug"], lt, link.get("context", ""), now)
            )
            total_links += 1

    if not args.dry_run:
        conn.commit()
    conn.close()
    print(json.dumps({
        "status": "ok" if not args.dry_run else "dry_run",
        "pages_processed": len(pages),
        "links_found": total_links,
    }))


def cmd_backlinks(args):
    conn = _connect(args.data_dir)
    backlinked = _get_backlinks(conn, args.slug)
    conn.close()
    print(json.dumps(backlinked, ensure_ascii=False, indent=2))


def cmd_stats(args):
    conn = _connect(args.data_dir)
    page_count = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    link_count = conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
    entity_dir_count = conn.execute("SELECT COUNT(*) FROM entity_dirs").fetchone()[0]
    type_counts = conn.execute(
        "SELECT type, COUNT(*) as cnt FROM pages GROUP BY type ORDER BY cnt DESC"
    ).fetchall()
    db_size = os.path.getsize(_db_path(args.data_dir)) if os.path.exists(_db_path(args.data_dir)) else 0
    conn.close()
    print(json.dumps({
        "page_count": page_count,
        "link_count": link_count,
        "entity_dir_count": entity_dir_count,
        "types": {r["type"]: r["cnt"] for r in type_counts},
        "db_size_bytes": db_size,
    }, ensure_ascii=False))


def _add_data_dir(p):
    p.add_argument("--data-dir", default="./gbrain-data",
                   help="Data directory (default: /instance/workspace/gbrain)")


def main():
    parser = argparse.ArgumentParser(description="gbrain-lite — SQLite FTS5 knowledge engine")
    _add_data_dir(parser)
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Initialize database")
    _add_data_dir(p_init)

    p_search = sub.add_parser("search", help="Keyword search")
    _add_data_dir(p_search)
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--limit", type=int, default=10)

    p_get = sub.add_parser("get", help="Get page by slug")
    _add_data_dir(p_get)
    p_get.add_argument("slug", help="Page slug")

    p_backlinks = sub.add_parser("backlinks", help="List pages linking to a slug")
    _add_data_dir(p_backlinks)
    p_backlinks.add_argument("slug", help="Page slug")

    p_put = sub.add_parser("put", help="Write/update page")
    _add_data_dir(p_put)
    p_put.add_argument("slug", help="Page slug")
    p_put.add_argument("--content", help="Page content (markdown)")
    p_put.add_argument("--file", help="Read content from file")

    p_list = sub.add_parser("list", help="List pages")
    _add_data_dir(p_list)
    p_list.add_argument("--type", help="Filter by type")
    p_list.add_argument("--limit", type=int, default=50)

    p_extract = sub.add_parser("extract", help="Extract links from pages")
    _add_data_dir(p_extract)
    p_extract.add_argument("mode", nargs="?", default="all", choices=["links", "all"])
    p_extract.add_argument("--dry-run", action="store_true")

    p_stats = sub.add_parser("stats", help="Brain statistics")
    _add_data_dir(p_stats)

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)

    handlers = {
        "init": cmd_init, "search": cmd_search, "get": cmd_get,
        "put": cmd_put, "list": cmd_list, "backlinks": cmd_backlinks,
        "extract": cmd_extract, "stats": cmd_stats,
    }
    handlers[args.command](args)


if __name__ == "__main__":
    main()
