"""FastAPI backend for the local Nintendo Game Tracker web app."""

from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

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
    CollectionCreate,
    CollectionUpdate,
    CoverFetchRequest,
    GameCreate,
    GameUpdate,
)
from app.seed import seed_database

STATIC_DIR = PROJECT_ROOT / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    if count == 0 and DEFAULT_SEED_PATH.exists():
        seed_database()
    yield


app = FastAPI(
    title="Nintendo Game Tracker",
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
        return compute_stats(conn)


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
    date_skipped = clean_str(payload.date_skipped)

    if new_status == "played" or new_played:
        new_status = "played"
        new_played = True
        if not date_played:
            date_played = today_iso()
        date_skipped = None
    else:
        date_played = None
        if new_status == "skipped" and not date_skipped:
            date_skipped = today_iso()
        elif new_status in {"inbox", "playing", "to_play", None}:
            date_skipped = None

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
                date_skipped,
                notes,
                link,
                play_status,
                cover_url,
                external_source,
                external_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                date_skipped,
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

        game = fetch_game_dict(conn, game_id)
        assert game is not None
    if not clean_str(game.get("cover_url")):
        backfill_manager.enqueue_background_fetch(get_db_path(), [game_id])
    return game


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
        new_date_skipped = (
            clean_str(updates["date_skipped"]) if "date_skipped" in updates else current["date_skipped"]
        )

        if "status" in updates:
            new_status = updates["status"]
            if new_status == "played":
                new_played = 1
                if not new_date_played and "date_played" not in updates:
                    new_date_played = today_iso()
                if "date_skipped" not in updates:
                    new_date_skipped = None
            else:
                new_played = 0
                if "date_played" not in updates:
                    new_date_played = None
                if "date_skipped" not in updates:
                    if new_status == "skipped" and not new_date_skipped:
                        new_date_skipped = today_iso()
                    elif new_status in {"playing", "to_play", "inbox", None}:
                        new_date_skipped = None
        elif "played" in updates:
            if updates["played"]:
                new_status = "played"
                new_played = 1
                if not new_date_played and "date_played" not in updates:
                    new_date_played = today_iso()
                if "date_skipped" not in updates:
                    new_date_skipped = None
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
            "date_skipped": new_date_skipped,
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
                    date_skipped = :date_skipped,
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
        if target_status is not None:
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
            result = import_games(
                conn,
                rows,
                default_source_batch=eff_batch,
                target_status=eff_status,
                target_collection=eff_collection,
                tag_existing_with_collection=eff_tag_existing,
                out_inserted_ids=inserted_ids,
            )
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
    payload = {
        "exported_at": today_iso(),
        "schema_version": 1,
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
    }
    filename = f"nintendo-game-tracker-backup-{today_iso()}.json"
    return JSONResponse(
        content=json.loads(json.dumps(payload)),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
