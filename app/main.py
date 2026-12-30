"""FastAPI backend for the local Simple Game Tracker web app."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import covers
from app.covers import (
    MAX_COVER_BYTES,
    backfill_manager,
    delete_unused_cover_file,
    fetch_and_apply_cover_for_game,
    get_covers_dir,
    save_cover_bytes,
    search_cover_candidates,
    validate_local_cover_filename,
)
from app.db import (
    DEFAULT_SEED_PATH,
    PROJECT_ROOT,
    clean_str,
    compute_stats,
    fetch_game_dict,
    fetch_games_list,
    get_conn,
    get_db_path,
    get_or_create_collection,
    init_db,
    normalize_edition_key,
    normalize_title,
    resolve_collection_row,
    slugify,
    today_iso,
)
from app.importer import CollectionNotFoundError, import_games, parse_csv_bytes
from app.metadata import search_game_metadata
from app.models import (
    BackfillRequest,
    BulkGameAction,
    CollectionCreate,
    CollectionUpdate,
    CoverFetchRequest,
    GameCreate,
    GameUpdate,
    IgnoredCreate,
    IgnoredRestore,
    ScanCreate,
    ScanFilters,
    ScanPreviewRequest,
    ScanUpdate,
)
from app.scan import (
    IGDBNotConfiguredError,
    ScanAlreadyRunningError,
    export_scan_payload,
    fetch_scan_options,
    preview_scan,
    run_scan,
    scan_scheduler,
)
from app.seed import seed_database

STATIC_DIR = PROJECT_ROOT / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    seed_override = clean_str(os.environ.get("GAME_TRACKER_SEED_ON_EMPTY"))
    if count == 0 and seed_override:
        seed_path = Path(seed_override)
        if seed_path.is_file():
            seed_database(seed_path=seed_path)
    scan_scheduler.start()
    try:
        yield
    finally:
        scan_scheduler.stop()


app = FastAPI(
    title="Simple Game Tracker",
    version="1.0.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend static/index.html not found.")
    return FileResponse(str(index_path))


@app.get("/favicon.ico", include_in_schema=False)
def serve_favicon() -> FileResponse:
    favicon_path = STATIC_DIR / "favicon.ico"
    if not favicon_path.exists():
        raise HTTPException(status_code=404, detail="Favicon not found.")
    return FileResponse(str(favicon_path), media_type="image/x-icon")


# --- Stats ---


@app.get("/api/stats")
def api_stats() -> dict[str, Any]:
    with get_conn() as conn:
        stats = compute_stats(conn)
    stats["scans_enabled"] = covers.igdb_client.is_configured()
    return stats


# --- Games CRUD ---


@app.get("/api/games")
def api_list_games(
    status_filter: str | None = Query(default=None, alias="status"),
    collection: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    batch: str | None = Query(default=None),
    played: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return fetch_games_list(
            conn,
            status=clean_str(status_filter),
            collection=clean_str(collection),
            platform=clean_str(platform),
            batch=clean_str(batch),
            played=clean_str(played),
            q=q,
        )


@app.post("/api/games", status_code=status.HTTP_201_CREATED)
def api_create_game(payload: GameCreate) -> dict[str, Any]:
    title = clean_str(payload.title)
    if not title:
        raise HTTPException(status_code=422, detail="Title cannot be blank.")
    norm_title = normalize_title(title)
    edition_key = normalize_edition_key(payload.edition_key)

    new_status = payload.status
    new_played = bool(payload.played)
    date_played = clean_str(payload.date_played)

    if new_status == "played" or new_played:
        new_status = "played"
        new_played = True
        if not date_played:
            date_played = today_iso()
    else:
        date_played = None

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id, title, status FROM games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        ).fetchone()
        if existing is not None:
            existing_status = existing["status"] or "collection-only"
            raise HTTPException(
                status_code=409,
                detail=f'"{existing["title"]}" already exists (status: {existing_status}).',
            )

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
                play_status,
                cover_url,
                external_source,
                external_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                norm_title,
                edition_key,
                clean_str(payload.platform),
                clean_str(payload.release_date),
                clean_str(payload.genre_tags),
                clean_str(payload.source_batch) or f"Manual Add – {today_iso()}",
                new_status,
                1 if new_played else 0,
                date_played,
                clean_str(payload.notes),
                clean_str(payload.link),
                payload.play_status,
                clean_str(payload.cover_url),
                clean_str(payload.external_source),
                clean_str(payload.external_id),
            ),
        )
        game_id = int(cursor.lastrowid)

        for col_ident in payload.collections:
            col_ident_clean = clean_str(col_ident)
            if not col_ident_clean:
                continue
            col_row = get_or_create_collection(conn, col_ident_clean)
            conn.execute(
                "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                (game_id, col_row["id"]),
            )

        # Manual add explicitly un-ignores any matching tombstone in ignored_games.
        ext_src = clean_str(payload.external_source)
        ext_id = clean_str(payload.external_id)
        conn.execute(
            "DELETE FROM ignored_games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        )
        if ext_src and ext_id:
            conn.execute(
                "DELETE FROM ignored_games WHERE external_source = ? AND external_id = ?",
                (ext_src, ext_id),
            )

        game = fetch_game_dict(conn, game_id)
        assert game is not None
    if not clean_str(game.get("cover_url")):
        backfill_manager.enqueue_background_fetch(get_db_path(), [game_id])
    return game


@app.post("/api/games/bulk")
def api_bulk_games(payload: BulkGameAction) -> dict[str, Any]:
    deduped_ids = list(dict.fromkeys(payload.game_ids))
    placeholders = ",".join("?" for _ in deduped_ids)

    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM games WHERE id IN ({placeholders})",
            deduped_ids,
        ).fetchall()
        rows_by_id = {int(r["id"]): r for r in rows}
        matched_ids = [gid for gid in deduped_ids if gid in rows_by_id]
        missing_ids = [gid for gid in deduped_ids if gid not in rows_by_id]

        if not matched_ids:
            raise HTTPException(status_code=404, detail="No matching games found.")

        matched_placeholders = ",".join("?" for _ in matched_ids)
        changed = 0

        if payload.action == "set_status":
            new_status = payload.status
            if new_status == "played":
                override_date = clean_str(payload.date_played)
                today = today_iso()
                for gid in matched_ids:
                    row = rows_by_id[gid]
                    eff_date = override_date or row["date_played"] or today
                    conn.execute(
                        """
                        UPDATE games
                        SET status = 'played',
                            played = 1,
                            date_played = ?,
                            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                        WHERE id = ?
                        """,
                        (eff_date, gid),
                    )
            else:
                conn.execute(
                    f"""
                    UPDATE games
                    SET status = ?,
                        played = 0,
                        date_played = NULL,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                    WHERE id IN ({matched_placeholders})
                    """,
                    [new_status, *matched_ids],
                )
            changed = len(matched_ids)

        elif payload.action == "add_collection":
            col = resolve_collection_row(conn, payload.collection or "")
            if col is None:
                raise HTTPException(status_code=404, detail=f"Collection not found: {payload.collection}")
            for gid in matched_ids:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                    (gid, col["id"]),
                )
                changed += cur.rowcount

        elif payload.action == "remove_collection":
            col = resolve_collection_row(conn, payload.collection or "")
            if col is None:
                raise HTTPException(status_code=404, detail=f"Collection not found: {payload.collection}")
            cur = conn.execute(
                f"DELETE FROM game_collections WHERE collection_id = ? AND game_id IN ({matched_placeholders})",
                [col["id"], *matched_ids],
            )
            changed = cur.rowcount

        elif payload.action == "move_collection":
            src = resolve_collection_row(conn, payload.from_collection or "")
            if src is None:
                raise HTTPException(status_code=404, detail=f"Collection not found: {payload.from_collection}")
            dst = resolve_collection_row(conn, payload.collection or "")
            if dst is None:
                raise HTTPException(status_code=404, detail=f"Collection not found: {payload.collection}")
            if src["id"] == dst["id"]:
                raise HTTPException(
                    status_code=422,
                    detail="Source and target collections must be different.",
                )
            changed_ids: set[int] = set()
            for gid in matched_ids:
                cur_ins = conn.execute(
                    "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                    (gid, dst["id"]),
                )
                if cur_ins.rowcount > 0:
                    changed_ids.add(gid)
            existing_src_rows = conn.execute(
                f"SELECT game_id FROM game_collections WHERE collection_id = ? AND game_id IN ({matched_placeholders})",
                [src["id"], *matched_ids],
            ).fetchall()
            if existing_src_rows:
                changed_ids.update(int(r["game_id"]) for r in existing_src_rows)
                conn.execute(
                    f"DELETE FROM game_collections WHERE collection_id = ? AND game_id IN ({matched_placeholders})",
                    [src["id"], *matched_ids],
                )
            changed = len(changed_ids)

        elif payload.action == "skip":
            today = today_iso()
            cover_urls: list[str] = []
            seen_covers: set[str] = set()
            for gid in matched_ids:
                row = rows_by_id[gid]
                conn.execute(
                    """
                    INSERT INTO ignored_games (
                        title, normalized_title, edition_key, external_source, external_id, date_skipped
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (normalized_title, edition_key) DO UPDATE SET
                        title = excluded.title,
                        external_source = COALESCE(excluded.external_source, ignored_games.external_source),
                        external_id = COALESCE(excluded.external_id, ignored_games.external_id),
                        date_skipped = excluded.date_skipped
                    """,
                    (
                        row["title"],
                        row["normalized_title"],
                        row["edition_key"],
                        row["external_source"],
                        row["external_id"],
                        today,
                    ),
                )
                c_url = clean_str(row["cover_url"])
                if c_url and c_url not in seen_covers:
                    seen_covers.add(c_url)
                    cover_urls.append(c_url)
            conn.execute(f"DELETE FROM games WHERE id IN ({matched_placeholders})", matched_ids)
            for c_url in cover_urls:
                delete_unused_cover_file(conn, c_url)
            changed = len(matched_ids)

        elif payload.action == "delete":
            cover_urls = []
            seen_covers = set()
            for gid in matched_ids:
                c_url = clean_str(rows_by_id[gid]["cover_url"])
                if c_url and c_url not in seen_covers:
                    seen_covers.add(c_url)
                    cover_urls.append(c_url)
            conn.execute(f"DELETE FROM games WHERE id IN ({matched_placeholders})", matched_ids)
            for c_url in cover_urls:
                delete_unused_cover_file(conn, c_url)
            changed = len(matched_ids)

        return {
            "action": payload.action,
            "affected": len(matched_ids),
            "changed": changed,
            "game_ids": matched_ids,
            "missing_ids": missing_ids,
        }


@app.patch("/api/games/{game_id}")
def api_update_game(game_id: int, payload: GameUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    with get_conn() as conn:
        current = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
        if current is None:
            raise HTTPException(status_code=404, detail="Game not found.")

        new_title = current["title"]
        new_norm_title = current["normalized_title"]
        new_edition_key = current["edition_key"]

        if "title" in updates:
            cleaned_title = clean_str(updates["title"])
            if not cleaned_title:
                raise HTTPException(status_code=422, detail="Title cannot be blank.")
            new_title = cleaned_title
            new_norm_title = normalize_title(cleaned_title)

        if "edition_key" in updates:
            new_edition_key = normalize_edition_key(updates["edition_key"])

        if (new_norm_title, new_edition_key) != (current["normalized_title"], current["edition_key"]):
            conflict = conn.execute(
                "SELECT id, title FROM games WHERE normalized_title = ? AND edition_key = ? AND id != ?",
                (new_norm_title, new_edition_key, game_id),
            ).fetchone()
            if conflict is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f'Another game already uses "{conflict["title"]}" with that edition key.',
                )

        if "collections" in updates and updates["collections"] is not None:
            effective_collection_count = sum(
                1 for col_ident in updates["collections"] if clean_str(col_ident)
            )
        else:
            effective_collection_count = conn.execute(
                "SELECT COUNT(*) FROM game_collections WHERE game_id = ?", (game_id,)
            ).fetchone()[0]

        new_status = current["status"]
        new_played = current["played"]
        new_date_played = (
            clean_str(updates["date_played"]) if "date_played" in updates else current["date_played"]
        )

        if "status" in updates:
            new_status = updates["status"]
            if new_status == "played":
                new_played = 1
                if not new_date_played and "date_played" not in updates:
                    new_date_played = today_iso()
            else:
                new_played = 0
                if "date_played" not in updates:
                    new_date_played = None
        elif "played" in updates:
            if updates["played"]:
                new_status = "played"
                new_played = 1
                if not new_date_played and "date_played" not in updates:
                    new_date_played = today_iso()
            else:
                new_played = 0
                if "date_played" not in updates:
                    new_date_played = None
                if current["status"] == "played":
                    new_status = None if effective_collection_count > 0 else "to_play"

        field_values = {
            "title": new_title,
            "normalized_title": new_norm_title,
            "edition_key": new_edition_key,
            "platform": clean_str(updates["platform"]) if "platform" in updates else current["platform"],
            "release_date": clean_str(updates["release_date"]) if "release_date" in updates else current["release_date"],
            "genre_tags": clean_str(updates["genre_tags"]) if "genre_tags" in updates else current["genre_tags"],
            "source_batch": clean_str(updates["source_batch"]) if "source_batch" in updates else current["source_batch"],
            "status": new_status,
            "played": new_played,
            "date_played": new_date_played,
            "notes": clean_str(updates["notes"]) if "notes" in updates else current["notes"],
            "link": clean_str(updates["link"]) if "link" in updates else current["link"],
            "play_status": updates["play_status"] if "play_status" in updates else current["play_status"],
            "cover_url": clean_str(updates["cover_url"]) if "cover_url" in updates else current["cover_url"],
            "external_source": (
                clean_str(updates["external_source"]) if "external_source" in updates else current["external_source"]
            ),
            "external_id": clean_str(updates["external_id"]) if "external_id" in updates else current["external_id"],
        }

        try:
            conn.execute(
                """
                UPDATE games
                SET title = :title,
                    normalized_title = :normalized_title,
                    edition_key = :edition_key,
                    platform = :platform,
                    release_date = :release_date,
                    genre_tags = :genre_tags,
                    source_batch = :source_batch,
                    status = :status,
                    played = :played,
                    date_played = :date_played,
                    notes = :notes,
                    link = :link,
                    play_status = :play_status,
                    cover_url = :cover_url,
                    external_source = :external_source,
                    external_id = :external_id,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                WHERE id = :id
                """,
                {**field_values, "id": game_id},
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        if "collections" in updates and updates["collections"] is not None:
            conn.execute("DELETE FROM game_collections WHERE game_id = ?", (game_id,))
            for col_ident in updates["collections"]:
                col_ident_clean = clean_str(col_ident)
                if not col_ident_clean:
                    continue
                col_row = get_or_create_collection(conn, col_ident_clean)
                conn.execute(
                    "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
                    (game_id, col_row["id"]),
                )

        if "cover_url" in updates and current["cover_url"] and current["cover_url"] != field_values["cover_url"]:
            delete_unused_cover_file(conn, current["cover_url"], exclude_game_id=game_id)

        # Renaming or updating external_id also clears any matching tombstone in ignored_games.
        conn.execute(
            "DELETE FROM ignored_games WHERE normalized_title = ? AND edition_key = ?",
            (new_norm_title, new_edition_key),
        )
        if field_values["external_source"] and field_values["external_id"]:
            conn.execute(
                "DELETE FROM ignored_games WHERE external_source = ? AND external_id = ?",
                (field_values["external_source"], field_values["external_id"]),
            )

        game = fetch_game_dict(conn, game_id)
        assert game is not None
        return game


@app.delete("/api/games/{game_id}")
def api_delete_game(game_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT id, title, cover_url FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        old_cover_url = row["cover_url"]
        conn.execute("DELETE FROM games WHERE id = ?", (game_id,))
        delete_unused_cover_file(conn, old_cover_url)
        return {"deleted": True, "id": game_id, "title": row["title"]}


@app.post("/api/games/{game_id}/skip")
def api_skip_game(game_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        today = today_iso()
        conn.execute(
            """
            INSERT INTO ignored_games (
                title, normalized_title, edition_key, external_source, external_id, date_skipped
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (normalized_title, edition_key) DO UPDATE SET
                title = excluded.title,
                external_source = COALESCE(excluded.external_source, ignored_games.external_source),
                external_id = COALESCE(excluded.external_id, ignored_games.external_id),
                date_skipped = excluded.date_skipped
            """,
            (
                row["title"],
                row["normalized_title"],
                row["edition_key"],
                row["external_source"],
                row["external_id"],
                today,
            ),
        )
        ignored_row = conn.execute(
            "SELECT * FROM ignored_games WHERE normalized_title = ? AND edition_key = ?",
            (row["normalized_title"], row["edition_key"]),
        ).fetchone()
        old_cover_url = row["cover_url"]
        conn.execute("DELETE FROM games WHERE id = ?", (game_id,))
        delete_unused_cover_file(conn, old_cover_url)
        assert ignored_row is not None
        return {
            "ignored": dict(ignored_row),
            "deleted_game_id": game_id,
        }


# --- Ignored Games (Lightweight Skipped Blocklist) ---


@app.get("/api/ignored")
def api_list_ignored(q: str | None = Query(default=None)) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if q and q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                """
                SELECT * FROM ignored_games
                WHERE title LIKE ? COLLATE NOCASE
                ORDER BY date_skipped DESC, normalized_title ASC
                """,
                (like,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ignored_games ORDER BY date_skipped DESC, normalized_title ASC"
            ).fetchall()
        return [dict(r) for r in rows]


@app.post("/api/ignored", status_code=status.HTTP_201_CREATED)
def api_create_ignored(payload: IgnoredCreate) -> dict[str, Any]:
    title = clean_str(payload.title)
    if not title:
        raise HTTPException(status_code=422, detail="Title cannot be blank.")
    norm_title = normalize_title(title)
    edition_key = normalize_edition_key(payload.edition_key)

    with get_conn() as conn:
        existing_game = conn.execute(
            "SELECT id, title FROM games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        ).fetchone()
        if existing_game is not None:
            raise HTTPException(
                status_code=409,
                detail=f'"{existing_game["title"]}" is already in your library. Use /api/games/{existing_game["id"]}/skip to skip it.',
            )
        existing_ignored = conn.execute(
            "SELECT id, title FROM ignored_games WHERE normalized_title = ? AND edition_key = ?",
            (norm_title, edition_key),
        ).fetchone()
        if existing_ignored is not None:
            raise HTTPException(
                status_code=409,
                detail=f'"{existing_ignored["title"]}" is already in Skipped.',
            )
        cur = conn.execute(
            """
            INSERT INTO ignored_games (
                title, normalized_title, edition_key, external_source, external_id, date_skipped
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                norm_title,
                edition_key,
                clean_str(payload.external_source),
                clean_str(payload.external_id),
                today_iso(),
            ),
        )
        row = conn.execute("SELECT * FROM ignored_games WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        assert row is not None
        return dict(row)


@app.post("/api/ignored/{ignored_id}/restore")
def api_restore_ignored(ignored_id: int, payload: IgnoredRestore | None = None) -> dict[str, Any]:
    body = payload or IgnoredRestore()
    target_status = body.status
    today = today_iso()
    played_val = 1 if target_status == "played" else 0
    date_played = today if target_status == "played" else None

    with get_conn() as conn:
        ign = conn.execute("SELECT * FROM ignored_games WHERE id = ?", (ignored_id,)).fetchone()
        if ign is None:
            raise HTTPException(status_code=404, detail="Ignored game not found.")
        conflict = conn.execute(
            "SELECT id, title FROM games WHERE normalized_title = ? AND edition_key = ?",
            (ign["normalized_title"], ign["edition_key"]),
        ).fetchone()
        if conflict is not None:
            raise HTTPException(
                status_code=409,
                detail=f'"{conflict["title"]}" already exists in your library.',
            )
        cur = conn.execute(
            """
            INSERT INTO games (
                title, normalized_title, edition_key, source_batch,
                status, played, date_played, external_source, external_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ign["title"],
                ign["normalized_title"],
                ign["edition_key"],
                f"Restored from Skipped – {today}",
                target_status,
                played_val,
                date_played,
                ign["external_source"],
                ign["external_id"],
            ),
        )
        new_game_id = int(cur.lastrowid)
        conn.execute("DELETE FROM ignored_games WHERE id = ?", (ignored_id,))
        game = fetch_game_dict(conn, new_game_id)
        assert game is not None

    backfill_manager.enqueue_background_fetch(get_db_path(), [new_game_id])
    return game


@app.delete("/api/ignored/{ignored_id}")
def api_delete_ignored(ignored_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT id, title FROM ignored_games WHERE id = ?", (ignored_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Ignored game not found.")
        conn.execute("DELETE FROM ignored_games WHERE id = ?", (ignored_id,))
        return {"deleted": True, "id": ignored_id, "title": row["title"]}


# --- Covers ---


@app.get("/covers/{filename}", include_in_schema=False)
def serve_cover_image(filename: str) -> FileResponse:
    safe_name = validate_local_cover_filename(filename)
    if safe_name is None:
        raise HTTPException(status_code=404, detail="Cover not found.")
    base_dir = get_covers_dir().resolve()
    target_path = (base_dir / safe_name).resolve()
    if base_dir not in target_path.parents or not target_path.is_file():
        raise HTTPException(status_code=404, detail="Cover not found.")
    return FileResponse(
        str(target_path),
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.get("/api/metadata/search")
def api_search_metadata(
    q: str = Query(..., min_length=1),
    platform: str | None = Query(default=None),
    limit: int = Query(default=8, ge=1, le=20),
) -> dict[str, Any]:
    return search_game_metadata(
        q,
        platform=clean_str(platform),
        limit=limit,
        db_path=get_db_path(),
    )


@app.get("/api/covers/search")
def api_search_covers(
    q: str = Query(..., min_length=1),
    platform: str | None = Query(default=None),
    link: str | None = Query(default=None),
    limit: int = Query(default=8, ge=1, le=20),
) -> dict[str, Any]:
    return search_cover_candidates(q, platform=clean_str(platform), link=clean_str(link), limit=limit)


@app.post("/api/games/{game_id}/cover/fetch")
def api_fetch_game_cover(
    game_id: int,
    payload: CoverFetchRequest | None = None,
) -> dict[str, Any]:
    body = payload or CoverFetchRequest()
    try:
        return fetch_and_apply_cover_for_game(
            get_db_path(),
            game_id,
            image_url=body.image_url,
            external_source=body.external_source,
            external_id=body.external_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/games/{game_id}/cover/upload")
async def api_upload_game_cover(
    game_id: int,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT id, cover_url FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        old_cover_url = row["cover_url"]

    raw_bytes = await file.read(MAX_COVER_BYTES + 1)
    if len(raw_bytes) > MAX_COVER_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Image exceeds maximum allowed size ({MAX_COVER_BYTES // (1024 * 1024)} MB).",
        )
    try:
        local_url = save_cover_bytes(raw_bytes, content_type=file.content_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE games
            SET cover_url = ?,
                external_source = 'upload',
                external_id = NULL,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (local_url, game_id),
        )
        if old_cover_url and old_cover_url != local_url:
            delete_unused_cover_file(conn, old_cover_url, exclude_game_id=game_id)
        game = fetch_game_dict(conn, game_id)
        assert game is not None
        return game


@app.delete("/api/games/{game_id}/cover")
def api_delete_game_cover(game_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT id, cover_url FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        old_cover_url = row["cover_url"]
        conn.execute(
            """
            UPDATE games
            SET cover_url = NULL,
                external_source = NULL,
                external_id = NULL,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (game_id,),
        )
        delete_unused_cover_file(conn, old_cover_url, exclude_game_id=game_id)
        game = fetch_game_dict(conn, game_id)
        assert game is not None
        return game


@app.post("/api/covers/backfill")
def api_start_cover_backfill(payload: BackfillRequest | None = None) -> dict[str, Any]:
    body = payload or BackfillRequest()
    return backfill_manager.start(
        get_db_path(),
        game_ids=body.game_ids,
        collection=body.collection,
        status=body.status,
        overwrite=body.overwrite,
    )


@app.get("/api/covers/backfill/status")
def api_cover_backfill_status() -> dict[str, Any]:
    return backfill_manager.get_status()


@app.post("/api/covers/backfill/cancel")
def api_cancel_cover_backfill() -> dict[str, Any]:
    return backfill_manager.cancel()


# --- Collections CRUD ---


@app.get("/api/collections")
def api_list_collections() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return compute_stats(conn)["collections"]


@app.post("/api/collections", status_code=status.HTTP_201_CREATED)
def api_create_collection(payload: CollectionCreate) -> dict[str, Any]:
    name = clean_str(payload.name)
    if not name:
        raise HTTPException(status_code=422, detail="Collection name cannot be blank.")
    slug = slugify(payload.slug) if clean_str(payload.slug) else slugify(name)

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT slug, name FROM collections WHERE slug = ? OR lower(name) = lower(?)",
            (slug, name),
        ).fetchone()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f'Collection "{existing["name"]}" already exists.',
            )
        conn.execute(
            """
            INSERT INTO collections (slug, name, description, display_mode, sort_order)
            VALUES (?, ?, ?, ?, ?)
            """,
            (slug, name, clean_str(payload.description), payload.display_mode, payload.sort_order),
        )
        for c in compute_stats(conn)["collections"]:
            if c["slug"] == slug:
                return c
        raise HTTPException(status_code=500, detail="Failed to read created collection.")


@app.patch("/api/collections/{slug}")
def api_update_collection(slug: str, payload: CollectionUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    with get_conn() as conn:
        current = resolve_collection_row(conn, slug)
        if current is None:
            raise HTTPException(status_code=404, detail="Collection not found.")

        new_name = current["name"]
        if "name" in updates:
            cleaned_name = clean_str(updates["name"])
            if not cleaned_name:
                raise HTTPException(status_code=422, detail="Collection name cannot be blank.")
            conflict = conn.execute(
                "SELECT id FROM collections WHERE lower(name) = lower(?) AND id != ?",
                (cleaned_name, current["id"]),
            ).fetchone()
            if conflict is not None:
                raise HTTPException(status_code=409, detail=f'Collection "{cleaned_name}" already exists.')
            new_name = cleaned_name

        new_desc = clean_str(updates["description"]) if "description" in updates else current["description"]
        new_mode = updates["display_mode"] if "display_mode" in updates else current["display_mode"]
        new_order = updates["sort_order"] if "sort_order" in updates else current["sort_order"]

        conn.execute(
            """
            UPDATE collections
            SET name = ?, description = ?, display_mode = ?, sort_order = ?
            WHERE id = ?
            """,
            (new_name, new_desc, new_mode, new_order, current["id"]),
        )
        for c in compute_stats(conn)["collections"]:
            if c["id"] == current["id"]:
                return c
        raise HTTPException(status_code=500, detail="Failed to load updated collection.")


@app.delete("/api/collections/{slug}")
def api_delete_collection(slug: str) -> dict[str, Any]:
    with get_conn() as conn:
        current = resolve_collection_row(conn, slug)
        if current is None:
            raise HTTPException(status_code=404, detail="Collection not found.")
        conn.execute("DELETE FROM collections WHERE id = ?", (current["id"],))
        return {"deleted": True, "slug": current["slug"], "name": current["name"]}


@app.post("/api/collections/{slug}/games/{game_id}")
def api_add_game_to_collection(slug: str, game_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        col = resolve_collection_row(conn, slug)
        if col is None:
            raise HTTPException(status_code=404, detail="Collection not found.")
        game_row = conn.execute("SELECT id FROM games WHERE id = ?", (game_id,)).fetchone()
        if game_row is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        conn.execute(
            "INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)",
            (game_id, col["id"]),
        )
        game = fetch_game_dict(conn, game_id)
        assert game is not None
        return game


@app.delete("/api/collections/{slug}/games/{game_id}")
def api_remove_game_from_collection(slug: str, game_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        col = resolve_collection_row(conn, slug)
        if col is None:
            raise HTTPException(status_code=404, detail="Collection not found.")
        conn.execute(
            "DELETE FROM game_collections WHERE game_id = ? AND collection_id = ?",
            (game_id, col["id"]),
        )
        game = fetch_game_dict(conn, game_id)
        if game is None:
            raise HTTPException(status_code=404, detail="Game not found.")
        return game


# --- Release Scans (Configurable IGDB) ---


def _serialize_scan_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    col = None
    if row["target_collection_id"] is not None:
        c_row = conn.execute(
            "SELECT id, slug, name FROM collections WHERE id = ?", (row["target_collection_id"],)
        ).fetchone()
        if c_row is not None:
            col = {"id": c_row["id"], "slug": c_row["slug"], "name": c_row["name"]}

    last_run_row = conn.execute(
        "SELECT * FROM scan_runs WHERE scan_id = ? ORDER BY started_at DESC, id DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    last_run = None
    if last_run_row is not None:
        last_run = dict(last_run_row)
        last_run["inserted_titles"] = json.loads(last_run["inserted_titles"] or "[]")

    next_due_at = None
    if row["enabled"] and row["schedule_days"]:
        if row["last_run_at"]:
            raw_last = row["last_run_at"].replace("Z", "+00:00")
            try:
                base_dt = datetime.fromisoformat(raw_last)
                if base_dt.tzinfo is None:
                    base_dt = base_dt.replace(tzinfo=timezone.utc)
                next_due_at = (base_dt + timedelta(days=int(row["schedule_days"]))).isoformat(timespec="seconds")
            except ValueError:
                next_due_at = None
        else:
            next_due_at = datetime.now().astimezone().isoformat(timespec="seconds")

    return {
        "id": row["id"],
        "name": row["name"],
        "enabled": bool(row["enabled"]),
        "filters": json.loads(row["filters"] or "{}"),
        "target_status": row["target_status"],
        "target_collection_id": row["target_collection_id"],
        "target_collection": col,
        "tag_existing_with_collection": bool(row["tag_existing_with_collection"]),
        "fetch_covers": bool(row["fetch_covers"]),
        "schedule_days": row["schedule_days"],
        "last_run_at": row["last_run_at"],
        "next_due_at": next_due_at,
        "last_run": last_run,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@app.get("/api/scan-options")
def api_scan_options(refresh: bool = Query(default=False)) -> dict[str, Any]:
    try:
        return fetch_scan_options(force_refresh=refresh)
    except IGDBNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load IGDB options: {exc}") from exc


@app.get("/api/scans")
def api_list_scans() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM scans ORDER BY lower(name) ASC").fetchall()
        return [_serialize_scan_row(conn, r) for r in rows]


@app.post("/api/scans", status_code=status.HTTP_201_CREATED)
def api_create_scan(payload: ScanCreate) -> dict[str, Any]:
    name = clean_str(payload.name)
    if not name:
        raise HTTPException(status_code=422, detail="Scan name cannot be blank.")
    name_key = name.lower()

    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM scans WHERE name_key = ?", (name_key,)).fetchone():
            raise HTTPException(status_code=409, detail=f'A scan named "{name}" already exists.')
        col_id = None
        if clean_str(payload.target_collection):
            c_row = resolve_collection_row(conn, payload.target_collection or "")
            if c_row is None:
                raise HTTPException(status_code=404, detail=f"Collection not found: {payload.target_collection}")
            col_id = int(c_row["id"])
        cur = conn.execute(
            """
            INSERT INTO scans (
                name, name_key, enabled, filters, target_status, target_collection_id,
                tag_existing_with_collection, fetch_covers, schedule_days
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                name_key,
                1 if payload.enabled else 0,
                json.dumps(payload.filters.model_dump()),
                payload.target_status,
                col_id,
                1 if payload.tag_existing_with_collection else 0,
                1 if payload.fetch_covers else 0,
                payload.schedule_days,
            ),
        )
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        assert row is not None
        return _serialize_scan_row(conn, row)


@app.patch("/api/scans/{scan_id}")
def api_update_scan(scan_id: int, payload: ScanUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    with get_conn() as conn:
        current = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if current is None:
            raise HTTPException(status_code=404, detail="Scan not found.")

        new_name = current["name"]
        new_key = current["name_key"]
        if "name" in updates:
            cleaned = clean_str(updates["name"])
            if not cleaned:
                raise HTTPException(status_code=422, detail="Scan name cannot be blank.")
            new_name = cleaned
            new_key = cleaned.lower()
            if new_key != current["name_key"] and conn.execute(
                "SELECT 1 FROM scans WHERE name_key = ? AND id != ?", (new_key, scan_id)
            ).fetchone():
                raise HTTPException(status_code=409, detail=f'A scan named "{cleaned}" already exists.')

        new_col_id = current["target_collection_id"]
        if "target_collection" in updates:
            tc = clean_str(updates["target_collection"])
            if not tc:
                new_col_id = None
            else:
                c_row = resolve_collection_row(conn, tc)
                if c_row is None:
                    raise HTTPException(status_code=404, detail=f"Collection not found: {tc}")
                new_col_id = int(c_row["id"])

        conn.execute(
            """
            UPDATE scans
            SET name = ?,
                name_key = ?,
                enabled = ?,
                filters = ?,
                target_status = ?,
                target_collection_id = ?,
                tag_existing_with_collection = ?,
                fetch_covers = ?,
                schedule_days = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (
                new_name,
                new_key,
                1 if updates.get("enabled", bool(current["enabled"])) else 0,
                json.dumps(payload.filters.model_dump()) if "filters" in updates and payload.filters is not None else current["filters"],
                updates["target_status"] if "target_status" in updates else current["target_status"],
                new_col_id,
                1 if updates.get("tag_existing_with_collection", bool(current["tag_existing_with_collection"])) else 0,
                1 if updates.get("fetch_covers", bool(current["fetch_covers"])) else 0,
                updates["schedule_days"] if "schedule_days" in updates else current["schedule_days"],
                scan_id,
            ),
        )
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
        assert row is not None
        return _serialize_scan_row(conn, row)


@app.delete("/api/scans/{scan_id}")
def api_delete_scan(scan_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT id, name FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Scan not found.")
        conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
        return {"deleted": True, "id": scan_id, "name": row["name"]}


@app.post("/api/scans/preview")
def api_preview_unsaved_scan(payload: ScanPreviewRequest) -> dict[str, Any]:
    try:
        return preview_scan(
            payload.filters,
            scan_name=clean_str(payload.name) or "Preview",
            target_status=payload.target_status,
            target_collection=clean_str(payload.target_collection),
            db_path=get_db_path(),
        )
    except IGDBNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Scan preview failed: {exc}") from exc


@app.post("/api/scans/{scan_id}/preview")
def api_preview_saved_scan(scan_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.*, c.slug AS collection_slug
            FROM scans s
            LEFT JOIN collections c ON c.id = s.target_collection_id
            WHERE s.id = ?
            """,
            (scan_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Scan not found.")
    filters = ScanFilters.model_validate(json.loads(row["filters"] or "{}"))
    try:
        return preview_scan(
            filters,
            scan_name=row["name"],
            target_status=row["target_status"],
            target_collection=row["collection_slug"],
            db_path=get_db_path(),
        )
    except IGDBNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Scan preview failed: {exc}") from exc


@app.post("/api/scans/{scan_id}/run")
def api_run_saved_scan(scan_id: int) -> dict[str, Any]:
    try:
        return run_scan(scan_id, trigger="manual", db_path=get_db_path())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (IGDBNotConfiguredError, ScanAlreadyRunningError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/scans/{scan_id}/runs")
def api_list_scan_runs(scan_id: int, limit: int = Query(default=20, ge=1, le=50)) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM scans WHERE id = ?", (scan_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Scan not found.")
        rows = conn.execute(
            "SELECT * FROM scan_runs WHERE scan_id = ? ORDER BY started_at DESC, id DESC LIMIT ?",
            (scan_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["inserted_titles"] = json.loads(d["inserted_titles"] or "[]")
            out.append(d)
        return out


@app.get("/api/scans/{scan_id}/export")
def api_export_scan(scan_id: int) -> JSONResponse:
    try:
        payload = export_scan_payload(scan_id, db_path=get_db_path())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except IGDBNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    filename = f"simple-game-tracker-scan-{today_iso()}.json"
    return JSONResponse(
        content=json.loads(json.dumps(payload)),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- Import & Export ---


@app.post("/api/import")
async def api_import_json(
    request: Request,
    source_batch: str | None = Query(default=None),
    target_status: str | None = Query(default=None),
    target_collection: str | None = Query(default=None),
    tag_existing_with_collection: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    is_backup_restore = (
        isinstance(body, dict)
        and "exported_at" in body
        and "target_status" not in body
        and target_status is None
    )

    if isinstance(body, list):
        rows = body
        eff_batch = source_batch
        eff_status = "inbox" if target_status is None else (None if target_status == "" else target_status)
        eff_collection = target_collection
        eff_tag_existing = tag_existing_with_collection
    elif isinstance(body, dict):
        if "games" not in body or not isinstance(body["games"], list):
            raise HTTPException(
                status_code=400,
                detail="JSON object must include a 'games' array (or send a bare JSON array).",
            )
        rows = body["games"]
        eff_batch = body.get("source_batch") if "source_batch" in body else source_batch
        if is_backup_restore:
            eff_status = "inbox"
        elif target_status is not None:
            eff_status = None if target_status == "" else target_status
        elif "target_status" in body:
            raw_st = body.get("target_status")
            eff_status = None if raw_st in (None, "") else raw_st
        else:
            eff_status = "inbox"
        eff_collection = body.get("target_collection") if body.get("target_collection") else target_collection
        eff_tag_existing = bool(body.get("tag_existing_with_collection", tag_existing_with_collection))
    else:
        raise HTTPException(status_code=400, detail="Expected a JSON object with 'games' or a JSON array.")

    inserted_ids: list[int] = []
    try:
        with get_conn() as conn:
            if is_backup_restore and isinstance(body, dict):
                for col in body.get("collections") or []:
                    if not isinstance(col, dict):
                        continue
                    c_name = clean_str(col.get("name"))
                    if not c_name:
                        continue
                    c_slug = slugify(clean_str(col.get("slug")) or c_name)
                    c_desc = clean_str(col.get("description"))
                    c_mode = col.get("display_mode") if col.get("display_mode") in {"table", "grid"} else "table"
                    c_order = int(col.get("sort_order", 0) or 0)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO collections (slug, name, description, display_mode, sort_order)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (c_slug, c_name, c_desc, c_mode, c_order),
                    )

            result = import_games(
                conn,
                rows,
                default_source_batch=eff_batch,
                target_status=eff_status,
                target_collection=eff_collection,
                tag_existing_with_collection=eff_tag_existing,
                preserve_row_status=is_backup_restore,
                out_inserted_ids=inserted_ids,
            )

            if is_backup_restore and isinstance(body, dict):
                ign_added = 0
                for ign in body.get("ignored_games") or []:
                    if not isinstance(ign, dict):
                        continue
                    ititle = clean_str(ign.get("title"))
                    if not ititle:
                        continue
                    inorm = normalize_title(ititle)
                    ied = normalize_edition_key(ign.get("edition_key"))
                    iext_src = clean_str(ign.get("external_source"))
                    iext_id = clean_str(ign.get("external_id"))
                    if conn.execute(
                        "SELECT 1 FROM games WHERE normalized_title = ? AND edition_key = ?",
                        (inorm, ied),
                    ).fetchone():
                        continue
                    if iext_src and iext_id and conn.execute(
                        "SELECT 1 FROM games WHERE external_source = ? AND external_id = ?",
                        (iext_src, iext_id),
                    ).fetchone():
                        continue
                    if iext_src and iext_id and conn.execute(
                        "SELECT 1 FROM ignored_games WHERE external_source = ? AND external_id = ?",
                        (iext_src, iext_id),
                    ).fetchone():
                        continue
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO ignored_games (
                            title, normalized_title, edition_key, external_source, external_id, date_skipped
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ititle,
                            inorm,
                            ied,
                            iext_src,
                            iext_id,
                            clean_str(ign.get("date_skipped")) or today_iso(),
                        ),
                    )
                    if cur.rowcount > 0:
                        ign_added += 1
                result["ignored_inserted"] = result.get("ignored_inserted", 0) + ign_added

                scans_added = 0
                for sc in body.get("scans") or []:
                    if not isinstance(sc, dict):
                        continue
                    s_name = clean_str(sc.get("name"))
                    if not s_name:
                        continue
                    s_key = s_name.lower()
                    if conn.execute("SELECT 1 FROM scans WHERE name_key = ?", (s_key,)).fetchone():
                        continue
                    raw_filters = sc.get("filters") or {}
                    if isinstance(raw_filters, str):
                        raw_filters = json.loads(raw_filters)
                    try:
                        validated_filters = ScanFilters.model_validate(raw_filters)
                    except Exception:
                        continue
                    s_col_id = None
                    tc = sc.get("target_collection")
                    tc_ident = (
                        clean_str(tc.get("slug") or tc.get("name"))
                        if isinstance(tc, dict)
                        else clean_str(tc)
                    )
                    if tc_ident:
                        c_row = resolve_collection_row(conn, tc_ident)
                        if c_row is not None:
                            s_col_id = int(c_row["id"])
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO scans (
                            name, name_key, enabled, filters, target_status, target_collection_id,
                            tag_existing_with_collection, fetch_covers, schedule_days
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s_name,
                            s_key,
                            1 if sc.get("enabled", True) else 0,
                            json.dumps(validated_filters.model_dump()),
                            sc.get("target_status", "inbox"),
                            s_col_id,
                            1 if sc.get("tag_existing_with_collection", False) else 0,
                            1 if sc.get("fetch_covers", True) else 0,
                            sc.get("schedule_days"),
                        ),
                    )
                    if cur.rowcount > 0:
                        scans_added += 1
                result["scans_inserted"] = scans_added
    except CollectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if inserted_ids:
        backfill_manager.enqueue_background_fetch(get_db_path(), inserted_ids)
    return result


@app.post("/api/import/csv")
async def api_import_csv(
    file: UploadFile = File(...),
    target_status: str = Form(default="inbox"),
    target_collection: str | None = Form(default=None),
    source_batch: str | None = Form(default=None),
    tag_existing_with_collection: bool = Form(default=False),
) -> dict[str, Any]:
    raw_bytes = await file.read()
    rows = parse_csv_bytes(raw_bytes)
    eff_status = None if target_status in ("", "none", "unassigned") else target_status
    inserted_ids: list[int] = []
    try:
        with get_conn() as conn:
            result = import_games(
                conn,
                rows,
                default_source_batch=source_batch,
                target_status=eff_status,
                target_collection=clean_str(target_collection),
                tag_existing_with_collection=tag_existing_with_collection,
                out_inserted_ids=inserted_ids,
            )
    except CollectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if inserted_ids:
        backfill_manager.enqueue_background_fetch(get_db_path(), inserted_ids)
    return result


@app.get("/api/export")
def api_export() -> JSONResponse:
    with get_conn() as conn:
        games = fetch_games_list(conn)
        stats = compute_stats(conn)
        ignored_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, normalized_title, edition_key, external_source, external_id, date_skipped, created_at "
                "FROM ignored_games ORDER BY date_skipped DESC, normalized_title ASC"
            ).fetchall()
        ]
        scan_rows = [
            {
                "name": r["name"],
                "enabled": bool(r["enabled"]),
                "filters": json.loads(r["filters"] or "{}"),
                "target_status": r["target_status"],
                "target_collection": r["collection_slug"],
                "tag_existing_with_collection": bool(r["tag_existing_with_collection"]),
                "fetch_covers": bool(r["fetch_covers"]),
                "schedule_days": r["schedule_days"],
            }
            for r in conn.execute(
                """
                SELECT s.*, c.slug AS collection_slug
                FROM scans s
                LEFT JOIN collections c ON c.id = s.target_collection_id
                ORDER BY lower(s.name) ASC
                """
            ).fetchall()
        ]
    payload = {
        "exported_at": today_iso(),
        "schema_version": 4,
        "counts": {
            "total_games": stats["total_games"],
            "inbox": stats["inbox"],
            "playing": stats["playing"],
            "to_play": stats["to_play"]["total"],
            "played": stats["played"],
            "skipped": stats["skipped"],
            "unassigned": stats["unassigned"],
            "collections": len(stats["collections"]),
        },
        "collections": stats["collections"],
        "games": games,
        "ignored_games": ignored_rows,
        "scans": scan_rows,
    }
    filename = f"simple-game-tracker-backup-{today_iso()}.json"
    return JSONResponse(
        content=json.loads(json.dumps(payload)),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
