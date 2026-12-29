"""Shared JSON and CSV import & case-insensitive deduplication service."""

from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any

from app.db import (
    VALID_STATUSES,
    clean_str,
    get_or_create_collection,
    normalize_edition_key,
    normalize_title,
    resolve_collection_row,
    today_iso,
)

CSV_HEADER_ALIASES: dict[str, str] = {
    "title": "title",
    "game title": "title",
    "game": "title",
    "name": "title",
    "platform": "platform",
    "system": "platform",
    "console": "platform",
    "release_date": "release_date",
    "release date": "release_date",
    "released": "release_date",
    "year": "release_date",
    "genre_tags": "genre_tags",
    "genre / tags": "genre_tags",
    "genre/tags": "genre_tags",
    "genre": "genre_tags",
    "genres": "genre_tags",
    "tags": "genre_tags",
    "source_batch": "source_batch",
    "source batch": "source_batch",
    "batch": "source_batch",
    "source": "source_batch",
    "notes": "notes",
    "note": "notes",
    "comments": "notes",
    "comment": "notes",
    "link": "link",
    "url": "link",
    "href": "link",
    "edition_key": "edition_key",
    "edition key": "edition_key",
    "edition": "edition_key",
    "cover_url": "cover_url",
    "cover url": "cover_url",
    "cover": "cover_url",
    "date_played": "date_played",
    "date played": "date_played",
    "date_skipped": "date_skipped",
    "date skipped": "date_skipped",
    "collection": "collections",
    "collections": "collections",
}


class CollectionNotFoundError(ValueError):
    """Raised when an explicit target collection does not exist."""


def _parse_collections_field(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        parts = value.replace(";", ",").split(",")
        return [p.strip() for p in parts if p.strip()]
    if isinstance(value, list):
        return [str(p).strip() for p in value if str(p).strip()]
    return []


def parse_csv_bytes(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Decode CSV bytes and map headers (case-insensitive + aliases) to game dicts."""
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []

    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        mapped: dict[str, Any] = {}
        has_any_value = False
        for header, val in raw_row.items():
            if header is None:
                continue
            key = " ".join(header.strip().lower().split())
            canonical = CSV_HEADER_ALIASES.get(key)
            if canonical is None:
                continue
            if val is not None and str(val).strip() != "":
                has_any_value = True
            if canonical == "collections":
                mapped["collections"] = _parse_collections_field(val)
            else:
                # Preserve first non-empty value if duplicate aliased headers exist.
                if canonical not in mapped or not clean_str(mapped.get(canonical)):
                    mapped[canonical] = clean_str(val)
        if has_any_value:
            rows.append(mapped)
    return rows


def import_games(
    conn: sqlite3.Connection,
    rows: list[dict[str, Any]],
    *,
    default_source_batch: str | None = None,
    target_status: str | None = "inbox",
    target_collection: str | None = None,
    tag_existing_with_collection: bool = False,
    out_inserted_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Insert new games with case-insensitive dedupe across ALL rows (including skipped)."""
    if target_status is not None and target_status not in VALID_STATUSES:
        raise ValueError(f"Invalid target_status: {target_status!r}")

    target_col_row: sqlite3.Row | None = None
    if clean_str(target_collection):
        target_col_row = resolve_collection_row(conn, target_collection or "")
        if target_col_row is None:
            raise CollectionNotFoundError(f"Collection not found: {target_collection}")

    fallback_batch = f"Manual Import – {today_iso()}"
    default_batch_clean = clean_str(default_source_batch)

    inserted = 0
    skipped_duplicates = 0
    errors = 0
    inserted_titles: list[str] = []
    duplicate_titles: list[str] = []
    error_details: list[str] = []

    for idx, raw in enumerate(rows, start=1):
        if not isinstance(raw, dict):
            errors += 1
            error_details.append(f"Row {idx}: expected JSON object.")
            continue

        title = clean_str(raw.get("title"))
        if not title:
            errors += 1
            error_details.append(f"Row {idx}: missing required 'title' field.")
            continue

        norm_title = normalize_title(title)
        edition_key = normalize_edition_key(raw.get("edition_key"))
        row_collections = _parse_collections_field(raw.get("collections"))

        existing = conn.execute(
            "SELECT id, title FROM games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        ).fetchone()

        if existing is not None:
            skipped_duplicates += 1
            duplicate_titles.append(title)
            if tag_existing_with_collection:
                if target_col_row is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                        (existing["id"], target_col_row["id"]),
                    )
                for col_name in row_collections:
                    col_row = get_or_create_collection(conn, col_name)
                    conn.execute(
                        "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                        (existing["id"], col_row["id"]),
                    )
            continue

        if conn.execute(
            "SELECT 1 FROM ignored_games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        ).fetchone() is not None:
            skipped_duplicates += 1
            duplicate_titles.append(title)
            continue

        source_batch = clean_str(raw.get("source_batch")) or default_batch_clean or fallback_batch
        played_val = 1 if target_status == "played" else 0
        date_played = (clean_str(raw.get("date_played")) or today_iso()) if target_status == "played" else None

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
                clean_str(raw.get("platform")),
                clean_str(raw.get("release_date")),
                clean_str(raw.get("genre_tags")),
                source_batch,
                target_status,
                played_val,
                date_played,
                clean_str(raw.get("notes")),
                clean_str(raw.get("link")),
                clean_str(raw.get("cover_url")),
                clean_str(raw.get("external_source")),
                clean_str(raw.get("external_id")),
            ),
        )
        game_id = int(cursor.lastrowid)

        if target_col_row is not None:
            conn.execute(
                "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                (game_id, target_col_row["id"]),
            )
        for col_name in row_collections:
            col_row = get_or_create_collection(conn, col_name)
            conn.execute(
                "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                (game_id, col_row["id"]),
            )

        inserted += 1
        inserted_titles.append(title)
        if out_inserted_ids is not None and not clean_str(raw.get("cover_url")):
            out_inserted_ids.append(game_id)

    return {
        "inserted": inserted,
        "skipped_duplicates": skipped_duplicates,
        "errors": errors,
        "inserted_titles": inserted_titles,
        "duplicate_titles": duplicate_titles,
        "error_details": error_details,
    }
