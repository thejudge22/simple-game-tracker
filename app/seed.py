"""Idempotent seeder loading multi-tab or flat sample library JSON into SQLite."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.db import (
    DEFAULT_SEED_PATH,
    VALID_STATUSES,
    clean_str,
    get_conn,
    get_or_create_collection,
    init_db,
    more_specific_date,
    normalize_edition_key,
    normalize_title,
    today_iso,
)


def _merge_notes(existing: str | None, incoming: str | None) -> str | None:
    existing_clean = clean_str(existing)
    incoming_clean = clean_str(incoming)
    if not incoming_clean:
        return existing_clean
    if not existing_clean:
        return incoming_clean
    if incoming_clean in existing_clean:
        return existing_clean
    return f"{existing_clean} | {incoming_clean}"


def _insert_ignored_if_missing(conn, row: dict[str, Any]) -> bool:
    title = clean_str(row.get("title"))
    if not title:
        raise ValueError(f"Ignored seed row missing title: {row!r}")
    norm_title = normalize_title(title)
    edition_key = normalize_edition_key(row.get("edition_key"))

    # Never ignore a title that already exists in games.
    if conn.execute(
        "SELECT 1 FROM games WHERE normalized_title = ? AND edition_key = ?",
        (norm_title, edition_key),
    ).fetchone():
        return False

    date_skipped = clean_str(row.get("date_skipped")) or today_iso()
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO ignored_games (
            title, normalized_title, edition_key, external_source, external_id, date_skipped
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            title,
            norm_title,
            edition_key,
            clean_str(row.get("external_source")),
            clean_str(row.get("external_id")),
            date_skipped,
        ),
    )
    return cur.rowcount > 0


def _insert_game_if_missing(
    conn,
    row: dict[str, Any],
    *,
    default_status: str | None,
) -> tuple[int, bool]:
    title = clean_str(row.get("title"))
    if not title:
        raise ValueError(f"Seed row missing title: {row!r}")
    norm_title = normalize_title(title)
    edition_key = normalize_edition_key(row.get("edition_key"))

    existing = conn.execute(
        "SELECT id FROM games WHERE normalized_title = ? AND edition_key = ?",
        (norm_title, edition_key),
    ).fetchone()
    if existing is not None:
        return int(existing["id"]), False

    if default_status is None:
        raw_status = row.get("status")
        status = raw_status if raw_status in VALID_STATUSES else None
    else:
        status = default_status

    played_val = 1 if (row.get("played") or status == "played") else 0
    if played_val == 1 and status is None:
        status = "played"
    date_played = clean_str(row.get("date_played"))
    if played_val == 1 and not date_played:
        date_played = today_iso()
    if played_val == 0:
        date_played = None

    cursor = conn.execute(
        """
        INSERT INTO games (
            title,
            normalized_title,
            edition_key,
            platform,
            release_date,
            genre_tags,
            source_batch,
            status,
            played,
            date_played,
            notes,
            link,
            cover_url,
            external_source,
            external_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            title,
            norm_title,
            edition_key,
            clean_str(row.get("platform")),
            clean_str(row.get("release_date")),
            clean_str(row.get("genre_tags")),
            clean_str(row.get("source_batch")),
            status,
            played_val,
            date_played,
            clean_str(row.get("notes")),
            clean_str(row.get("link")),
            clean_str(row.get("cover_url")),
            clean_str(row.get("external_source")),
            clean_str(row.get("external_id")),
        ),
    )
    return int(cursor.lastrowid), True


def _merge_game_metadata(conn, existing, row: dict[str, Any]) -> bool:
    new_release_date = more_specific_date(existing["release_date"], row.get("release_date"))
    new_link = clean_str(existing["link"]) or clean_str(row.get("link"))
    new_genre = clean_str(existing["genre_tags"]) or clean_str(row.get("genre_tags"))
    new_platform = clean_str(existing["platform"]) or clean_str(row.get("platform"))
    new_notes = _merge_notes(existing["notes"], row.get("notes"))

    changed = (
        new_release_date != existing["release_date"]
        or new_link != existing["link"]
        or new_genre != existing["genre_tags"]
        or new_platform != existing["platform"]
        or new_notes != existing["notes"]
    )
    if changed:
        conn.execute(
            """
            UPDATE games
            SET release_date = ?,
                link = ?,
                genre_tags = ?,
                platform = ?,
                notes = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (new_release_date, new_link, new_genre, new_platform, new_notes, int(existing["id"])),
        )
    return changed


def _upsert_collection(conn, col: dict[str, Any]) -> int:
    slug = clean_str(col.get("slug"))
    name = clean_str(col.get("name")) or slug
    if not name:
        raise ValueError(f"Collection seed missing name/slug: {col!r}")
    description = clean_str(col.get("description"))
    display_mode = col.get("display_mode") if col.get("display_mode") in {"table", "grid"} else "table"
    sort_order = int(col.get("sort_order", 0) or 0)

    if slug:
        conn.execute(
            """
            INSERT OR IGNORE INTO collections (slug, name, description, display_mode, sort_order)
            VALUES (?, ?, ?, ?, ?)
            """,
            (slug, name, description, display_mode, sort_order),
        )
        row = conn.execute("SELECT id FROM collections WHERE slug = ?", (slug,)).fetchone()
        if row is not None:
            return int(row["id"])

    return int(get_or_create_collection(conn, name, description=description)["id"])


def seed_database(
    db_path: Path | str | None = None,
    seed_path: Path | str | None = None,
) -> dict[str, Any]:
    """Initialize schema and idempotently load multi-tab or flat sample library JSON."""
    resolved_db = init_db(db_path)
    resolved_seed = Path(seed_path) if seed_path is not None else DEFAULT_SEED_PATH
    data = json.loads(resolved_seed.read_text(encoding="utf-8"))

    inserted = 0
    merged = 0
    ignored_inserted = 0

    with get_conn(resolved_db) as conn:
        if "tabs" in data and isinstance(data["tabs"], dict):
            metadata = data.get("metadata", {})
            tabs = data["tabs"]
            col_meta_by_key: dict[str, dict[str, Any]] = {}
            for col in metadata.get("collections_seed", []):
                col_id = _upsert_collection(conn, col)
                slug = clean_str(col.get("slug"))
                if slug:
                    col_meta_by_key[slug] = {**col, "id": col_id}
                    col_meta_by_key[slug.replace("-", "_")] = {**col, "id": col_id}

            # Status tabs (inbox, playing, to_play, played)
            for tab_key in ("inbox", "playing", "to_play", "played"):
                for row in tabs.get(tab_key, []):
                    _, created = _insert_game_if_missing(conn, row, default_status=tab_key)
                    if created:
                        inserted += 1

            # Skipped tab routes to ignored_games (v4)
            for row in tabs.get("skipped", []):
                if _insert_ignored_if_missing(conn, row):
                    ignored_inserted += 1

            # Any remaining tabs are treated as collections
            reserved_tabs = {"inbox", "playing", "to_play", "played", "skipped"}
            for tab_key, rows in tabs.items():
                if tab_key in reserved_tabs or not isinstance(rows, list):
                    continue
                if tab_key in col_meta_by_key:
                    col_id = int(col_meta_by_key[tab_key]["id"])
                else:
                    pretty_name = tab_key.replace("_", " ").replace("-", " ").title()
                    col_id = int(get_or_create_collection(conn, pretty_name)["id"])

                for row in rows:
                    title = clean_str(row.get("title"))
                    if not title:
                        raise ValueError(f"Collection '{tab_key}' seed row missing title: {row!r}")
                    norm_title = normalize_title(title)
                    edition_key = normalize_edition_key(row.get("edition_key"))
                    existing = conn.execute(
                        "SELECT * FROM games WHERE normalized_title = ? AND edition_key = ?",
                        (norm_title, edition_key),
                    ).fetchone()
                    if existing is None:
                        game_id, _ = _insert_game_if_missing(conn, row, default_status=None)
                        inserted += 1
                    else:
                        game_id = int(existing["id"])
                        if _merge_game_metadata(conn, existing, row):
                            merged += 1
                    conn.execute(
                        "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                        (game_id, col_id),
                    )
        else:
            # Flat library format: {"collections": [...], "games": [...], "ignored_games": [...]}
            for col in data.get("collections", []):
                if isinstance(col, dict):
                    _upsert_collection(conn, col)

            for row in data.get("games", []):
                if not isinstance(row, dict):
                    continue
                if row.get("status") == "skipped":
                    if _insert_ignored_if_missing(conn, row):
                        ignored_inserted += 1
                    continue
                game_id, created = _insert_game_if_missing(conn, row, default_status=None)
                if created:
                    inserted += 1
                for col_ref in row.get("collections") or []:
                    ident = col_ref.get("slug") or col_ref.get("name") if isinstance(col_ref, dict) else col_ref
                    ident_clean = clean_str(ident)
                    if not ident_clean:
                        continue
                    col_row = get_or_create_collection(conn, ident_clean)
                    conn.execute(
                        "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                        (game_id, int(col_row["id"])),
                    )

            for row in data.get("ignored_games", []):
                if isinstance(row, dict) and _insert_ignored_if_missing(conn, row):
                    ignored_inserted += 1

        total_games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        inbox = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'inbox'").fetchone()[0]
        playing = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'playing'").fetchone()[0]
        to_play = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'to_play'").fetchone()[0]
        played = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'played' OR played = 1").fetchone()[0]
        skipped = conn.execute("SELECT COUNT(*) FROM ignored_games").fetchone()[0]
        unassigned = conn.execute("SELECT COUNT(*) FROM games WHERE status IS NULL").fetchone()[0]
        collections_count = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
        game_collections_count = conn.execute("SELECT COUNT(*) FROM game_collections").fetchone()[0]

    return {
        "db_path": str(resolved_db),
        "inserted_this_run": inserted,
        "merged_this_run": merged,
        "ignored_inserted_this_run": ignored_inserted,
        "total_games": total_games,
        "inbox": inbox,
        "playing": playing,
        "to_play": to_play,
        "played": played,
        "skipped": skipped,
        "unassigned": unassigned,
        "collections": collections_count,
        "game_collections": game_collections_count,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Seed Simple Game Tracker SQLite database from a JSON file.")
    parser.add_argument("--file", dest="seed_file", default=None, help="Path to seed JSON file (default: examples/sample_library.json).")
    parser.add_argument("--db", dest="db_file", default=None, help="Path to SQLite DB file (default: GAME_TRACKER_DB or data/games.db).")
    args = parser.parse_args(argv)
    summary = seed_database(db_path=args.db_file, seed_path=args.seed_file)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
