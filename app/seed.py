"""Idempotent seeder loading seed_data.json into SQLite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.db import (
    DEFAULT_SEED_PATH,
    clean_str,
    get_conn,
    get_or_create_collection,
    init_db,
    more_specific_date,
    normalize_edition_key,
    normalize_title,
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

    status = row.get("status") if default_status is None else default_status
    played_val = 1 if row.get("played") else 0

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
            date_skipped,
            notes,
            link,
            cover_url
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            clean_str(row.get("date_played")),
            clean_str(row.get("date_skipped")),
            clean_str(row.get("notes")),
            clean_str(row.get("link")),
            clean_str(row.get("cover_url")),
        ),
    )
    return int(cursor.lastrowid), True


def seed_database(
    db_path: Path | str | None = None,
    seed_path: Path | str | None = None,
) -> dict[str, Any]:
    """Initialize schema and idempotently load all tabs from seed_data.json."""
    resolved_db = init_db(db_path)
    resolved_seed = Path(seed_path) if seed_path is not None else DEFAULT_SEED_PATH
    data = json.loads(resolved_seed.read_text(encoding="utf-8"))

    metadata = data.get("metadata", {})
    tabs = data.get("tabs", {})

    inserted = 0
    merged = 0

    with get_conn(resolved_db) as conn:
        # 1. Seed collections from metadata
        for col in metadata.get("collections_seed", []):
            slug = col["slug"]
            name = col["name"]
            description = clean_str(col.get("description"))
            conn.execute(
                "INSERT OR IGNORE INTO collections (slug, name, description) VALUES (?, ?, ?)",
                (slug, name, description),
            )

        # Ensure mario-games collection exists even if metadata omits it
        mario_col = conn.execute(
            "SELECT * FROM collections WHERE slug = ?",
            ("mario-games",),
        ).fetchone()
        if mario_col is None:
            mario_col = get_or_create_collection(conn, "Mario Games")
        mario_col_id = int(mario_col["id"])

        # 2. Load inbox, to_play, and skipped tabs in order
        for tab_key, status in (
            ("inbox", "inbox"),
            ("to_play", "to_play"),
            ("skipped", "skipped"),
        ):
            for row in tabs.get(tab_key, []):
                _, created = _insert_game_if_missing(conn, row, default_status=status)
                if created:
                    inserted += 1

        # 3. Load mario_games tab and merge cross-tab overlaps cleanly
        for row in tabs.get("mario_games", []):
            title = clean_str(row.get("title"))
            if not title:
                raise ValueError(f"Mario Games seed row missing title: {row!r}")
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
                        (new_release_date, new_link, new_genre, new_platform, new_notes, game_id),
                    )
                    merged += 1

            conn.execute(
                "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                (game_id, mario_col_id),
            )

        # Compute summary counts
        total_games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        inbox = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'inbox'").fetchone()[0]
        to_play = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'to_play'").fetchone()[0]
        skipped = conn.execute("SELECT COUNT(*) FROM games WHERE status = 'skipped'").fetchone()[0]
        unassigned = conn.execute("SELECT COUNT(*) FROM games WHERE status IS NULL").fetchone()[0]
        collections_count = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
        game_collections_count = conn.execute("SELECT COUNT(*) FROM game_collections").fetchone()[0]
        mario_count = conn.execute(
            "SELECT COUNT(*) FROM game_collections WHERE collection_id = ?",
            (mario_col_id,),
        ).fetchone()[0]

    return {
        "db_path": str(resolved_db),
        "inserted_this_run": inserted,
        "merged_this_run": merged,
        "total_games": total_games,
        "inbox": inbox,
        "to_play": to_play,
        "skipped": skipped,
        "unassigned": unassigned,
        "collections": collections_count,
        "game_collections": game_collections_count,
        "mario_games": mario_count,
    }


def main() -> None:
    summary = seed_database()
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
