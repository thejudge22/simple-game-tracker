"""SQLite database connection, schema management, migrations, and helpers."""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

from app.config import load_dotenv_if_present

load_dotenv_if_present()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "games.db"
LEGACY_DB_PATH = PROJECT_ROOT / "data" / "nintendo_games.db"
DEFAULT_SEED_PATH = PROJECT_ROOT / "examples" / "sample_library.json"

SCHEMA_VERSION = 4

CANONICAL_PLATFORMS: list[str] = [
    # PC & Handheld PC
    "PC",
    "Mac",
    "Linux",
    "Steam Deck",
    # Nintendo
    "Switch 2",
    "Switch",
    "Switch / Switch 2",
    "Wii U",
    "Wii",
    "GameCube",
    "N64",
    "SNES",
    "NES",
    "3DS",
    "DS",
    "GBA",
    "GB/GBC",
    # PlayStation
    "PS5",
    "PS4",
    "PS3",
    "PS2",
    "PS1",
    "PS Vita",
    "PSP",
    # Xbox
    "Xbox Series X|S",
    "Xbox One",
    "Xbox 360",
    "Xbox",
    # Sega & Mobile
    "Dreamcast",
    "Saturn",
    "Genesis",
    "iOS",
    "Android",
    "Other",
]

VALID_STATUSES = {"inbox", "playing", "to_play", "played"}
VALID_PLAY_STATUSES = {"unplayed", "playing", "completed", "dropped", "on_hold"}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    normalized_title TEXT NOT NULL,
    edition_key TEXT NOT NULL DEFAULT '',
    platform TEXT,
    release_date TEXT,                -- 'YYYY-MM-DD', 'YYYY', 'TBD', or NULL
    genre_tags TEXT,
    source_batch TEXT,
    status TEXT CHECK (status IN ('inbox', 'playing', 'to_play', 'played') OR status IS NULL),
    played INTEGER NOT NULL DEFAULT 0 CHECK (played IN (0, 1)),
    date_played TEXT,                 -- 'YYYY-MM-DD' or NULL
    notes TEXT,
    link TEXT,
    play_status TEXT DEFAULT NULL CHECK (play_status IN ('unplayed', 'playing', 'completed', 'dropped', 'on_hold') OR play_status IS NULL),
    cover_url TEXT,
    external_source TEXT,
    external_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (normalized_title, edition_key)
);

CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,        -- e.g. 'favorites'
    name TEXT NOT NULL UNIQUE,        -- e.g. 'Favorites'
    description TEXT,
    display_mode TEXT NOT NULL DEFAULT 'table' CHECK (display_mode IN ('table', 'grid')),
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS game_collections (
    game_id INTEGER NOT NULL,
    collection_id INTEGER NOT NULL,
    position INTEGER,
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (game_id, collection_id),
    FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ignored_games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    normalized_title TEXT NOT NULL,
    edition_key TEXT NOT NULL DEFAULT '',
    external_source TEXT,
    external_id TEXT,
    date_skipped TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (normalized_title, edition_key)
);

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1,
    filters TEXT NOT NULL DEFAULT '{}',
    target_status TEXT DEFAULT 'inbox'
        CHECK (target_status IN ('inbox', 'playing', 'to_play', 'played') OR target_status IS NULL),
    target_collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
    tag_existing_with_collection INTEGER NOT NULL DEFAULT 0,
    fetch_covers INTEGER NOT NULL DEFAULT 1,
    schedule_days INTEGER CHECK (schedule_days IS NULL OR schedule_days >= 1),
    last_run_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    trigger TEXT NOT NULL CHECK (trigger IN ('manual', 'cli', 'schedule')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'error')),
    fetched_count INTEGER NOT NULL DEFAULT 0,
    matched_count INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    skipped_duplicates INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    inserted_titles TEXT NOT NULL DEFAULT '[]',
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_games_status ON games(status);
CREATE INDEX IF NOT EXISTS idx_games_platform ON games(platform);
CREATE INDEX IF NOT EXISTS idx_games_source_batch ON games(source_batch);
CREATE INDEX IF NOT EXISTS idx_games_norm_title ON games(normalized_title);
CREATE INDEX IF NOT EXISTS idx_games_external ON games(external_source, external_id);
CREATE INDEX IF NOT EXISTS idx_gc_collection ON game_collections(collection_id);
CREATE INDEX IF NOT EXISTS idx_ignored_norm_title ON ignored_games(normalized_title);
CREATE INDEX IF NOT EXISTS idx_ignored_external ON ignored_games(external_source, external_id);
CREATE INDEX IF NOT EXISTS idx_scan_runs_scan ON scan_runs(scan_id, started_at DESC);
"""

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR_RE = re.compile(r"^\d{4}$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def resolve_default_db_path(data_dir: Path | None = None) -> Path:
    """Resolve default DB path, falling back to legacy nintendo_games.db if present."""
    if data_dir is not None:
        modern = data_dir / "games.db"
        legacy = data_dir / "nintendo_games.db"
    else:
        modern = DEFAULT_DB_PATH
        legacy = LEGACY_DB_PATH
    if modern.exists():
        return modern
    if legacy.exists():
        return legacy
    return modern


def get_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve the active SQLite database path."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("GAME_TRACKER_DB")
    if env_path:
        return Path(env_path)
    return resolve_default_db_path()


def normalize_title(title: str) -> str:
    """Collapse whitespace and lowercase for deduplication matching."""
    return " ".join(title.strip().lower().split())


def normalize_edition_key(edition_key: str | None) -> str:
    """Ensure edition_key is never NULL so UNIQUE(normalized_title, edition_key) works."""
    return (edition_key or "").strip().lower()


def slugify(name: str) -> str:
    """Generate a URL-safe slug from a collection name."""
    slug = _NON_ALNUM_RE.sub("-", name.strip().lower()).strip("-")
    return slug or "collection"


def today_iso() -> str:
    """Return today's local date as YYYY-MM-DD."""
    return date.today().isoformat()


def clean_str(value: str | None) -> str | None:
    """Trim whitespace and coerce empty strings to None."""
    if value is None:
        return None
    stripped = str(value).strip()
    return stripped or None


def _date_specificity(value: str | None) -> int:
    cleaned = clean_str(value)
    if not cleaned:
        return 0
    if _ISO_DATE_RE.match(cleaned):
        return 3
    if _YEAR_RE.match(cleaned):
        return 2
    return 1


def more_specific_date(existing: str | None, incoming: str | None) -> str | None:
    """Return the more specific release date; ties keep existing."""
    existing_clean = clean_str(existing)
    incoming_clean = clean_str(incoming)
    if _date_specificity(incoming_clean) > _date_specificity(existing_clean):
        return incoming_clean
    return existing_clean


def open_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode, foreign keys, and Row factory."""
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def get_conn(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a SQLite connection that commits or rolls back."""
    conn = open_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


_STATUS_PLAYED_CHECK_RE = re.compile(r"\bstatus\s+TEXT\s+CHECK\s*\([^)]*'played'", re.IGNORECASE)
_STATUS_PLAYING_CHECK_RE = re.compile(r"\bstatus\s+TEXT\s+CHECK\s*\([^)]*'playing'", re.IGNORECASE)
_STATUS_SKIPPED_CHECK_RE = re.compile(r"\bstatus\s+TEXT\s+CHECK\s*\([^)]*'skipped'", re.IGNORECASE)


def _migrate_games_table_v4(conn: sqlite3.Connection) -> None:
    """Rebuild games table to v4 (no 'skipped' status / date_skipped); migrate uncollected skipped rows to ignored_games."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'games'"
    ).fetchone()
    if row is None:
        return
    table_sql = row["sql"] or ""
    game_cols = _column_names(conn, "games")
    already_v4 = (
        _STATUS_PLAYED_CHECK_RE.search(table_sql)
        and _STATUS_PLAYING_CHECK_RE.search(table_sql)
        and not _STATUS_SKIPPED_CHECK_RE.search(table_sql)
        and "date_skipped" not in game_cols
    )
    if already_v4:
        return

    migrated_cover_urls: list[str] = []
    if "date_skipped" in game_cols:
        date_expr = (
            "COALESCE(NULLIF(trim(date_skipped), ''), substr(updated_at, 1, 10), strftime('%Y-%m-%d', 'now'))"
        )
    else:
        date_expr = "COALESCE(substr(updated_at, 1, 10), strftime('%Y-%m-%d', 'now'))"

    uncollected_skipped = conn.execute(
        """
        SELECT cover_url FROM games
        WHERE status = 'skipped'
          AND cover_url IS NOT NULL
          AND trim(cover_url) != ''
          AND NOT EXISTS (SELECT 1 FROM game_collections gc WHERE gc.game_id = games.id)
        """
    ).fetchall()
    migrated_cover_urls = [r["cover_url"] for r in uncollected_skipped if r["cover_url"]]

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.execute("BEGIN")
        conn.execute(
            f"""
            INSERT OR IGNORE INTO ignored_games (
                title, normalized_title, edition_key, external_source, external_id, date_skipped
            )
            SELECT
                title, normalized_title, edition_key, external_source, external_id, {date_expr}
            FROM games
            WHERE status = 'skipped'
              AND NOT EXISTS (SELECT 1 FROM game_collections gc WHERE gc.game_id = games.id)
            """
        )
        conn.execute(
            """
            CREATE TABLE games_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                normalized_title TEXT NOT NULL,
                edition_key TEXT NOT NULL DEFAULT '',
                platform TEXT,
                release_date TEXT,                -- 'YYYY-MM-DD', 'YYYY', 'TBD', or NULL
                genre_tags TEXT,
                source_batch TEXT,
                status TEXT CHECK (status IN ('inbox', 'playing', 'to_play', 'played') OR status IS NULL),
                played INTEGER NOT NULL DEFAULT 0 CHECK (played IN (0, 1)),
                date_played TEXT,                 -- 'YYYY-MM-DD' or NULL
                notes TEXT,
                link TEXT,
                play_status TEXT DEFAULT NULL CHECK (play_status IN ('unplayed', 'playing', 'completed', 'dropped', 'on_hold') OR play_status IS NULL),
                cover_url TEXT,
                external_source TEXT,
                external_id TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                UNIQUE (normalized_title, edition_key)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO games_new (
                id, title, normalized_title, edition_key, platform, release_date,
                genre_tags, source_batch, status, played, date_played,
                notes, link, play_status, cover_url, external_source, external_id,
                created_at, updated_at
            )
            SELECT
                id, title, normalized_title, edition_key, platform, release_date,
                genre_tags, source_batch,
                CASE
                    WHEN played = 1 THEN 'played'
                    WHEN status = 'skipped' THEN NULL
                    ELSE status
                END,
                played, date_played,
                notes, link, play_status, cover_url, external_source, external_id,
                created_at, updated_at
            FROM games
            WHERE NOT (
                status = 'skipped'
                AND NOT EXISTS (SELECT 1 FROM game_collections gc WHERE gc.game_id = games.id)
            )
            """
        )
        conn.execute("DROP TABLE games")
        conn.execute("ALTER TABLE games_new RENAME TO games")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_status ON games(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_platform ON games(platform)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_source_batch ON games(source_batch)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_norm_title ON games(normalized_title)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_external ON games(external_source, external_id)")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")

    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_errors:
        raise RuntimeError(f"Foreign key check failed after v4 migration: {fk_errors}")

    if migrated_cover_urls:
        from app.covers import delete_unused_cover_file

        for cover_url in migrated_cover_urls:
            delete_unused_cover_file(conn, cover_url)


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Ensure future-ready columns and constraints exist for any pre-existing DB file."""
    current_version = conn.execute("PRAGMA user_version").fetchone()[0]

    game_cols = _column_names(conn, "games")
    if "play_status" not in game_cols:
        conn.execute(
            "ALTER TABLE games ADD COLUMN play_status TEXT DEFAULT NULL "
            "CHECK (play_status IN ('unplayed', 'playing', 'completed', 'dropped', 'on_hold') OR play_status IS NULL)"
        )
    if "cover_url" not in game_cols:
        conn.execute("ALTER TABLE games ADD COLUMN cover_url TEXT")
    if "external_source" not in game_cols:
        conn.execute("ALTER TABLE games ADD COLUMN external_source TEXT")
    if "external_id" not in game_cols:
        conn.execute("ALTER TABLE games ADD COLUMN external_id TEXT")

    col_cols = _column_names(conn, "collections")
    if "display_mode" not in col_cols:
        conn.execute(
            "ALTER TABLE collections ADD COLUMN display_mode TEXT NOT NULL DEFAULT 'table' "
            "CHECK (display_mode IN ('table', 'grid'))"
        )
    if "sort_order" not in col_cols:
        conn.execute("ALTER TABLE collections ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")

    gc_cols = _column_names(conn, "game_collections")
    if "position" not in gc_cols:
        conn.execute("ALTER TABLE game_collections ADD COLUMN position INTEGER")

    _migrate_games_table_v4(conn)

    if current_version < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def init_db(db_path: Path | str | None = None) -> Path:
    """Create schema and indexes if missing and run idempotent migrations."""
    path = get_db_path(db_path)
    with get_conn(path) as conn:
        conn.executescript(SCHEMA_SQL)
        _apply_migrations(conn)
    return path


def fetch_game_dict(conn: sqlite3.Connection, game_id: int) -> dict | None:
    """Fetch a single game row with its embedded collection summaries."""
    row = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if row is None:
        return None
    collections = conn.execute(
        """
        SELECT c.slug, c.name
        FROM collections c
        JOIN game_collections gc ON gc.collection_id = c.id
        WHERE gc.game_id = ?
        ORDER BY c.sort_order ASC, lower(c.name) ASC
        """,
        (game_id,),
    ).fetchall()
    return _row_to_game_dict(row, [{"slug": c["slug"], "name": c["name"]} for c in collections])


def fetch_games_list(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    collection: str | None = None,
    platform: str | None = None,
    batch: str | None = None,
    played: str | None = None,
    q: str | None = None,
) -> list[dict]:
    """Query games with optional filters and attach collection badges efficiently."""
    clauses: list[str] = []
    params: list[object] = []

    if status is not None and status != "":
        if status == "unassigned":
            clauses.append("g.status IS NULL")
        else:
            clauses.append("g.status = ?")
            params.append(status)

    if collection:
        clauses.append(
            """
            EXISTS (
                SELECT 1 FROM game_collections gc_f
                JOIN collections c_f ON c_f.id = gc_f.collection_id
                WHERE gc_f.game_id = g.id AND (c_f.slug = ? OR lower(c_f.name) = lower(?))
            )
            """
        )
        params.extend([collection, collection])

    if platform:
        clauses.append("g.platform = ?")
        params.append(platform)

    if batch:
        clauses.append("g.source_batch = ?")
        params.append(batch)

    if played is not None and played != "":
        p_norm = str(played).strip().lower()
        if p_norm in {"1", "true", "played", "yes"}:
            clauses.append("g.played = 1")
        elif p_norm in {"0", "false", "unplayed", "no"}:
            clauses.append("g.played = 0")

    if q and q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(g.title LIKE ? COLLATE NOCASE OR COALESCE(g.genre_tags, '') LIKE ? COLLATE NOCASE "
            "OR COALESCE(g.notes, '') LIKE ? COLLATE NOCASE)"
        )
        params.extend([like, like, like])

    sql = "SELECT g.* FROM games g"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY g.normalized_title ASC, g.edition_key ASC"

    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return []

    game_ids = [r["id"] for r in rows]
    placeholders = ",".join("?" for _ in game_ids)
    col_rows = conn.execute(
        f"""
        SELECT gc.game_id, c.slug, c.name
        FROM game_collections gc
        JOIN collections c ON c.id = gc.collection_id
        WHERE gc.game_id IN ({placeholders})
        ORDER BY c.sort_order ASC, lower(c.name) ASC
        """,
        game_ids,
    ).fetchall()

    cols_by_game: dict[int, list[dict[str, str]]] = {}
    for c in col_rows:
        cols_by_game.setdefault(c["game_id"], []).append({"slug": c["slug"], "name": c["name"]})

    return [_row_to_game_dict(r, cols_by_game.get(r["id"], [])) for r in rows]


def _row_to_game_dict(row: sqlite3.Row, collections: list[dict[str, str]]) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "normalized_title": row["normalized_title"],
        "edition_key": row["edition_key"],
        "platform": row["platform"],
        "release_date": row["release_date"],
        "genre_tags": row["genre_tags"],
        "source_batch": row["source_batch"],
        "status": row["status"],
        "played": bool(row["played"]),
        "date_played": row["date_played"],
        "notes": row["notes"],
        "link": row["link"],
        "play_status": row["play_status"],
        "cover_url": row["cover_url"],
        "external_source": row["external_source"],
        "external_id": row["external_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "collections": collections,
    }


def resolve_collection_row(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row | None:
    """Resolve a collection by exact slug or case-insensitive name."""
    ident = identifier.strip()
    if not ident:
        return None
    return conn.execute(
        "SELECT * FROM collections WHERE slug = ? OR lower(name) = lower(?)",
        (ident, ident),
    ).fetchone()


def get_or_create_collection(
    conn: sqlite3.Connection,
    name_or_slug: str,
    description: str | None = None,
) -> sqlite3.Row:
    """Return existing collection row or create one with a unique slug."""
    existing = resolve_collection_row(conn, name_or_slug)
    if existing is not None:
        return existing

    clean_name = name_or_slug.strip()
    base_slug = slugify(clean_name)
    slug = base_slug
    counter = 2
    while conn.execute("SELECT 1 FROM collections WHERE slug = ?", (slug,)).fetchone():
        slug = f"{base_slug}-{counter}"
        counter += 1

    conn.execute(
        "INSERT INTO collections (slug, name, description) VALUES (?, ?, ?)",
        (slug, clean_name, clean_str(description)),
    )
    row = conn.execute("SELECT * FROM collections WHERE slug = ?", (slug,)).fetchone()
    assert row is not None
    return row


def compute_stats(conn: sqlite3.Connection) -> dict:
    """Compute dashboard counters, collection summaries, batches, and platforms."""
    total_games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    total_played = conn.execute(
        "SELECT COUNT(*) FROM games WHERE status = 'played' OR played = 1"
    ).fetchone()[0]
    inbox_count = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'inbox'").fetchone()[0]
    playing_count = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'playing'").fetchone()[0]
    to_play_total = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'to_play'").fetchone()[0]
    to_play_played = conn.execute(
        "SELECT COUNT(*) FROM games WHERE status = 'to_play' AND played = 1"
    ).fetchone()[0]
    skipped_count = conn.execute("SELECT COUNT(*) FROM ignored_games").fetchone()[0]
    unassigned_count = conn.execute("SELECT COUNT(*) FROM games WHERE status IS NULL").fetchone()[0]
    missing_covers = conn.execute(
        "SELECT COUNT(*) FROM games WHERE cover_url IS NULL OR trim(cover_url) = ''"
    ).fetchone()[0]

    col_rows = conn.execute(
        """
        SELECT
            c.id,
            c.slug,
            c.name,
            c.description,
            c.display_mode,
            c.sort_order,
            c.created_at,
            COUNT(g.id) AS total,
            COALESCE(SUM(CASE WHEN g.played = 1 THEN 1 ELSE 0 END), 0) AS played
        FROM collections c
        LEFT JOIN game_collections gc ON gc.collection_id = c.id
        LEFT JOIN games g ON g.id = gc.game_id
        GROUP BY c.id
        ORDER BY c.sort_order ASC, lower(c.name) ASC
        """
    ).fetchall()

    collections = [
        {
            "id": r["id"],
            "slug": r["slug"],
            "name": r["name"],
            "description": r["description"],
            "display_mode": r["display_mode"],
            "sort_order": r["sort_order"],
            "created_at": r["created_at"],
            "total": r["total"],
            "played": r["played"],
            "remaining": r["total"] - r["played"],
        }
        for r in col_rows
    ]

    batches = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT source_batch FROM games WHERE source_batch IS NOT NULL ORDER BY source_batch"
        ).fetchall()
    ]

    canonical_lower = {p.lower() for p in CANONICAL_PLATFORMS}
    custom_seen: set[str] = set()
    custom_platforms: list[str] = []
    for (plat_raw,) in conn.execute(
        "SELECT DISTINCT platform FROM games WHERE platform IS NOT NULL AND trim(platform) != ''"
    ).fetchall():
        cleaned = str(plat_raw).strip()
        key = cleaned.lower()
        if key not in canonical_lower and key not in custom_seen:
            custom_seen.add(key)
            custom_platforms.append(cleaned)
    custom_platforms.sort(key=str.lower)

    base_platforms = [p for p in CANONICAL_PLATFORMS if p != "Other"]
    merged_platforms = [*base_platforms, *custom_platforms, "Other"]

    return {
        "total_games": total_games,
        "inbox": inbox_count,
        "playing": playing_count,
        "played": total_played,
        "to_play": {
            "total": to_play_total,
            "played": to_play_played,
            "remaining": to_play_total - to_play_played,
        },
        "skipped": skipped_count,
        "unassigned": unassigned_count,
        "missing_covers": missing_covers,
        "all": {
            "total": total_games,
            "played": total_played,
            "remaining": total_games - total_played,
        },
        "collections": collections,
        "batches": batches,
        "platforms": merged_platforms,
    }
