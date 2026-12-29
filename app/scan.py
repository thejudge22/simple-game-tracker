"""Configurable IGDB release scan engine, scheduler, export contract, and CLI."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app import covers
from app.db import (
    clean_str,
    get_conn,
    get_db_path,
    init_db,
    normalize_edition_key,
    normalize_title,
    resolve_collection_row,
)
from app.importer import find_existing_game, find_existing_ignored, import_games
from app.metadata import (
    extract_igdb_genre_tags,
    map_igdb_platforms,
    select_igdb_link,
    trim_summary,
)
from app.models import ScanFilters

_OPTIONS_TTL_SECONDS = 24 * 60 * 60
_options_lock = threading.Lock()
_options_cache: tuple[float, dict[str, Any]] | None = None

_scan_run_locks_guard = threading.Lock()
_scan_run_locks: dict[int, threading.Lock] = {}

_SCAN_FIELDS = (
    "id,name,slug,url,game_type,hypes,created_at,first_release_date,summary,"
    "genres.id,genres.name,themes.id,themes.name,game_modes,platforms.id,platforms.name,"
    "release_dates.platform,release_dates.date,release_dates.date_format,"
    "release_dates.release_region,release_dates.human,websites.url,cover.image_id"
)

_MAX_RUN_HISTORY_PER_SCAN = 50


class ScanAlreadyRunningError(RuntimeError):
    """Raised when a scan is already executing."""


class IGDBNotConfiguredError(RuntimeError):
    """Raised when IGDB credentials are missing."""


def _clear_options_cache() -> None:
    global _options_cache
    with _options_lock:
        _options_cache = None


def _get_scan_lock(scan_id: int) -> threading.Lock:
    with _scan_run_locks_guard:
        lock = _scan_run_locks.get(scan_id)
        if lock is None:
            lock = threading.Lock()
            _scan_run_locks[scan_id] = lock
        return lock


def _now_local_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone().isoformat(timespec="seconds")


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _format_batch_name(scan_name: str, run_date: date) -> str:
    month = run_date.strftime("%B")
    return f"Scan: {scan_name} – {month} {run_date.day}, {run_date.year}"


def _active_client(client=None):
    return client if client is not None else covers.igdb_client


def _require_configured(client) -> None:
    if not client.is_configured():
        raise IGDBNotConfiguredError("IGDB credentials not configured")


def fetch_scan_options(client=None, *, force_refresh: bool = False) -> dict[str, Any]:
    """Fetch live IGDB filter option lists, cached in process memory for 24h."""
    global _options_cache
    igdb = _active_client(client)
    _require_configured(igdb)

    now = time.monotonic()
    if not force_refresh and client is None:
        with _options_lock:
            if _options_cache is not None and (now - _options_cache[0]) < _OPTIONS_TTL_SECONDS:
                return _options_cache[1]

    raw_platforms = igdb.query_endpoint("platforms", "fields id,name,abbreviation; limit 500;")
    raw_types = igdb.query_endpoint("game_types", "fields id,type; limit 500;")
    raw_genres = igdb.query_endpoint("genres", "fields id,name; limit 500;")
    raw_themes = igdb.query_endpoint("themes", "fields id,name; limit 500;")
    raw_modes = igdb.query_endpoint("game_modes", "fields id,name; limit 500;")
    raw_regions = igdb.query_endpoint("release_date_regions", "fields id,region; limit 500;")

    platforms = [
        {
            "id": int(r["id"]),
            "name": str(r.get("name") or f"Platform #{r['id']}"),
            "abbreviation": clean_str(r.get("abbreviation")),
            "known": int(r["id"]) in covers.ALL_KNOWN_IGDB_IDS,
        }
        for r in raw_platforms
        if isinstance(r, dict) and r.get("id") is not None
    ]
    platforms.sort(key=lambda p: (not p["known"], p["name"].lower()))

    def _norm_items(rows: list[dict[str, Any]], label_key: str) -> list[dict[str, Any]]:
        out = [
            {
                "id": int(r["id"]),
                "name": str(r.get(label_key) or r.get("name") or f"#{r['id']}"),
            }
            for r in rows
            if isinstance(r, dict) and r.get("id") is not None
        ]
        out.sort(key=lambda x: x["name"].lower())
        return out

    result = {
        "platforms": platforms,
        "game_types": _norm_items(raw_types, "type"),
        "genres": _norm_items(raw_genres, "name"),
        "themes": _norm_items(raw_themes, "name"),
        "game_modes": _norm_items(raw_modes, "name"),
        "release_regions": _norm_items(raw_regions, "region"),
    }

    if client is None:
        with _options_lock:
            _options_cache = (now, result)
    return result


# --- Filter Matching & Mapping ---


@dataclass
class MatchResult:
    matched: bool
    qualifying_release: dict[str, Any] | None = None
    qualifying_platform_ids: set[int] | None = None
    drop_reason: str | None = None


def _extract_ids(items: Any) -> set[int]:
    ids: set[int] = set()
    for item in items or []:
        if isinstance(item, dict):
            val = item.get("id")
            if isinstance(val, int) and not isinstance(val, bool):
                ids.add(val)
        elif isinstance(item, int) and not isinstance(item, bool):
            ids.add(item)
    return ids


def _rd_platform_id(rd: dict[str, Any]) -> int | None:
    plat = rd.get("platform")
    if isinstance(plat, dict):
        pid = plat.get("id")
        return int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
    if isinstance(plat, int) and not isinstance(plat, bool):
        return plat
    return None


def _rd_region_id(rd: dict[str, Any]) -> int | None:
    reg = rd.get("release_region", rd.get("region"))
    if isinstance(reg, dict):
        rid = reg.get("id")
        return int(rid) if isinstance(rid, int) and not isinstance(rid, bool) else None
    if isinstance(reg, int) and not isinstance(reg, bool):
        return reg
    return None


def _ts_to_utc_date(ts: Any) -> date | None:
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).date()
    except (OverflowError, OSError, ValueError):
        return None


def matches(game: dict[str, Any], filters: ScanFilters, today: date) -> MatchResult:
    """Authoritative local filter check enforcing single-release platform+window+region semantics."""
    target_platforms = set(filters.platform_ids)
    target_regions = set(filters.release_region_ids)
    win_start = today - timedelta(days=filters.window.past_days)
    win_end = today + timedelta(days=filters.window.future_days)

    qualifying_releases: list[tuple[date, dict[str, Any]]] = []
    qualifying_plat_ids: set[int] = set()

    for rd in game.get("release_dates") or []:
        if not isinstance(rd, dict):
            continue
        pid = _rd_platform_id(rd)
        if pid is None or pid not in target_platforms:
            continue
        if target_regions:
            rid = _rd_region_id(rd)
            if rid is None or rid not in target_regions:
                continue
        rel_date = _ts_to_utc_date(rd.get("date"))
        if rel_date is None:
            continue
        if win_start <= rel_date <= win_end:
            qualifying_releases.append((rel_date, rd))
            qualifying_plat_ids.add(pid)

    chosen_release: dict[str, Any] | None = None
    if qualifying_releases:
        qualifying_releases.sort(key=lambda pair: pair[0])
        chosen_release = qualifying_releases[0][1]
    elif filters.newly_added_days is not None:
        game_plat_ids = _extract_ids(game.get("platforms"))
        matching_plats = game_plat_ids & target_platforms
        created_date = _ts_to_utc_date(game.get("created_at"))
        cutoff = today - timedelta(days=filters.newly_added_days)
        if matching_plats and created_date is not None and created_date >= cutoff:
            qualifying_plat_ids = matching_plats
            chosen_release = None
        else:
            return MatchResult(False, drop_reason="window")
    else:
        return MatchResult(False, drop_reason="window")

    # Game type filter
    if filters.game_type_ids:
        g_type = game.get("game_type", game.get("category"))
        if not isinstance(g_type, int) or g_type not in set(filters.game_type_ids):
            return MatchResult(False, drop_reason="game_type")

    # Hypes filter
    if filters.min_hypes > 0:
        hypes = game.get("hypes")
        if not isinstance(hypes, (int, float)) or hypes < filters.min_hypes:
            return MatchResult(False, drop_reason="min_hypes")

    # Genres
    genre_ids = _extract_ids(game.get("genres"))
    if filters.genre_ids_any and not (genre_ids & set(filters.genre_ids_any)):
        return MatchResult(False, drop_reason="genre")
    if filters.genre_ids_none and (genre_ids & set(filters.genre_ids_none)):
        return MatchResult(False, drop_reason="genre")

    # Themes
    theme_ids = _extract_ids(game.get("themes"))
    if filters.theme_ids_any and not (theme_ids & set(filters.theme_ids_any)):
        return MatchResult(False, drop_reason="theme")
    if filters.theme_ids_none and (theme_ids & set(filters.theme_ids_none)):
        return MatchResult(False, drop_reason="theme")

    # Game modes
    if filters.game_mode_ids_any:
        mode_ids = _extract_ids(game.get("game_modes"))
        if not (mode_ids & set(filters.game_mode_ids_any)):
            return MatchResult(False, drop_reason="game_mode")

    # Title exclusions
    if filters.title_exclude:
        title_low = str(game.get("name") or "").lower()
        for phrase in filters.title_exclude:
            p_clean = phrase.strip().lower()
            if p_clean and p_clean in title_low:
                return MatchResult(False, drop_reason="title_exclude")

    return MatchResult(
        matched=True,
        qualifying_release=chosen_release,
        qualifying_platform_ids=qualifying_plat_ids,
    )


def _format_release_date_and_caveat(rd: dict[str, Any] | None) -> tuple[str | None, str | None]:
    if rd is None:
        return None, None

    date_format = rd.get("date_format", rd.get("category"))
    human = clean_str(rd.get("human"))
    rel_date = _ts_to_utc_date(rd.get("date"))

    # TBD
    if date_format == 7 or (human and human.upper() == "TBD"):
        return "TBD", None

    # Quarter (3=YYYYQ1, 4=YYYYQ2/Q, etc. or human starts with Q)
    if date_format in {3, 4} or (human and len(human) >= 2 and human[0].upper() == "Q" and human[1].isdigit()):
        year = str(rel_date.year) if rel_date else None
        if not year and human:
            for tok in human.split():
                if tok.isdigit() and len(tok) == 4:
                    year = tok
                    break
        caveat = f"release window: {human}" if human else None
        return year, caveat

    # Month + Year
    if date_format == 1:
        year = str(rel_date.year) if rel_date else None
        caveat = f"release window: {human}" if human else (
            f"release window: {rel_date.strftime('%b %Y')}" if rel_date else None
        )
        return year, caveat

    # Year only
    if date_format == 2:
        if rel_date:
            return str(rel_date.year), None
        if human and human.isdigit() and len(human) == 4:
            return human, None
        return None, None

    # Exact day (0) or fallback with date
    if rel_date:
        return rel_date.isoformat(), None
    return None, None


def _resolve_scan_platform(game: dict[str, Any], qualifying_plat_ids: set[int]) -> str | None:
    if not qualifying_plat_ids:
        return None
    known_ids = qualifying_plat_ids & covers.ALL_KNOWN_IGDB_IDS
    if known_ids:
        return map_igdb_platforms(known_ids)

    names_by_id: dict[int, str] = {}
    for p in game.get("platforms") or []:
        if isinstance(p, dict) and p.get("id") is not None and p.get("name"):
            names_by_id[int(p["id"])] = str(p["name"]).strip()
    for pid in sorted(qualifying_plat_ids):
        if pid in names_by_id:
            return names_by_id[pid]
    return "Other"


def map_igdb_game_to_import_row(
    game: dict[str, Any],
    match_result: MatchResult,
    *,
    scan_name: str,
    today: date,
) -> dict[str, Any]:
    """Convert a matched IGDB game row into an import-compatible dict."""
    title = clean_str(game.get("name")) or ""
    plat_ids = set(match_result.qualifying_platform_ids or ())
    platform = _resolve_scan_platform(game, plat_ids)
    release_date, window_caveat = _format_release_date_and_caveat(match_result.qualifying_release)
    summary = trim_summary(game.get("summary"), 200)
    notes_parts = [p for p in (summary, window_caveat) if p]
    notes = " | ".join(notes_parts) if notes_parts else None

    return {
        "title": title,
        "platform": platform,
        "release_date": release_date,
        "genre_tags": extract_igdb_genre_tags(game),
        "source_batch": _format_batch_name(scan_name, today),
        "notes": notes,
        "link": select_igdb_link(game),
        "edition_key": "",
        "external_source": "igdb",
        "external_id": str(game.get("id") or ""),
    }


# --- Querying, Preview, Run, Export ---


def build_apicalypse_where(filters: ScanFilters, today: date) -> str:
    """Build inclusive server-side narrowing clause; local matches() stays authoritative."""
    plat_list = ",".join(str(int(pid)) for pid in filters.platform_ids)
    win_start_dt = datetime.combine(today - timedelta(days=filters.window.past_days), datetime.min.time(), tzinfo=timezone.utc)
    win_end_dt = datetime.combine(today + timedelta(days=filters.window.future_days), datetime.max.time(), tzinfo=timezone.utc)
    start_ts = int(win_start_dt.timestamp())
    end_ts = int(win_end_dt.timestamp())

    clauses = [f"platforms = ({plat_list})"]
    date_clause = f"(release_dates.date >= {start_ts} & release_dates.date <= {end_ts})"
    if filters.newly_added_days is not None:
        created_cutoff = int(
            datetime.combine(today - timedelta(days=filters.newly_added_days), datetime.min.time(), tzinfo=timezone.utc).timestamp()
        )
        clauses.append(f"({date_clause} | created_at >= {created_cutoff})")
    else:
        clauses.append(date_clause)

    if filters.game_type_ids:
        t_list = ",".join(str(int(tid)) for tid in filters.game_type_ids)
        clauses.append(f"game_type = ({t_list})")
    if filters.min_hypes > 0:
        clauses.append(f"hypes >= {int(filters.min_hypes)}")

    return " & ".join(clauses)


def fetch_igdb_scan_rows(filters: ScanFilters, today: date, client=None) -> list[dict[str, Any]]:
    """Paginate all matching IGDB /games rows into memory before importing anything."""
    igdb = _active_client(client)
    _require_configured(igdb)

    where_clause = build_apicalypse_where(filters, today)
    all_rows: list[dict[str, Any]] = []
    offset = 0
    page_size = 500
    while True:
        body = (
            f"fields {_SCAN_FIELDS}; "
            f"where {where_clause}; "
            f"sort id asc; limit {page_size}; offset {offset};"
        )
        page = igdb.query_endpoint("games", body)
        if not isinstance(page, list) or not page:
            break
        all_rows.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    return all_rows


def _filter_and_map(
    raw_rows: list[dict[str, Any]],
    filters: ScanFilters,
    *,
    scan_name: str,
    today: date,
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, int]]:
    mapped_rows: list[dict[str, Any]] = []
    cover_ids_by_ext: dict[str, str] = {}
    stage_drops: dict[str, int] = {
        "fetched": len(raw_rows),
        "window": 0,
        "game_type": 0,
        "min_hypes": 0,
        "genre": 0,
        "theme": 0,
        "game_mode": 0,
        "title_exclude": 0,
        "matched": 0,
    }
    for raw in raw_rows:
        if not isinstance(raw, dict):
            continue
        res = matches(raw, filters, today)
        if not res.matched:
            key = res.drop_reason or "window"
            stage_drops[key] = stage_drops.get(key, 0) + 1
            continue
        row = map_igdb_game_to_import_row(raw, res, scan_name=scan_name, today=today)
        mapped_rows.append(row)
        cover = raw.get("cover") if isinstance(raw.get("cover"), dict) else {}
        image_id = cover.get("image_id") if cover else None
        if image_id and row["external_id"]:
            cover_ids_by_ext[row["external_id"]] = str(image_id)
    stage_drops["matched"] = len(mapped_rows)
    return mapped_rows, cover_ids_by_ext, stage_drops


def preview_scan(
    filters: ScanFilters,
    *,
    scan_name: str = "Preview",
    target_status: str | None = "inbox",
    target_collection: str | None = None,
    db_path: Path | str | None = None,
    today: date | None = None,
    client=None,
) -> dict[str, Any]:
    """Dry-run a filter set against IGDB and classify rows against games and ignored_games."""
    run_date = today or date.today()
    raw_rows = fetch_igdb_scan_rows(filters, run_date, client=client)
    mapped_rows, _cover_ids, stage_drops = _filter_and_map(
        raw_rows, filters, scan_name=scan_name, today=run_date
    )

    new_items: list[dict[str, Any]] = []
    duplicate_items: list[dict[str, Any]] = []
    invalid_items: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        for row in mapped_rows:
            title = clean_str(row.get("title"))
            if not title:
                invalid_items.append({"title": "", "reason": "Missing title"})
                continue
            norm = normalize_title(title)
            ed = normalize_edition_key(row.get("edition_key"))
            ext_src = clean_str(row.get("external_source"))
            ext_id = clean_str(row.get("external_id"))

            existing_game = find_existing_game(conn, norm, ed, ext_src, ext_id)
            if existing_game is not None:
                duplicate_items.append(
                    {
                        **row,
                        "existing_id": existing_game["id"],
                        "existing_title": existing_game["title"],
                        "existing_status": existing_game["status"] or "collection_only",
                    }
                )
                continue

            existing_ignored = find_existing_ignored(conn, norm, ed, ext_src, ext_id)
            if existing_ignored is not None:
                duplicate_items.append(
                    {
                        **row,
                        "ignored_id": existing_ignored["id"],
                        "existing_title": existing_ignored["title"],
                        "existing_status": "skipped",
                        "date_skipped": existing_ignored["date_skipped"],
                    }
                )
                continue

            new_items.append(row)

    return {
        "fetched_count": stage_drops["fetched"],
        "matched_count": stage_drops["matched"],
        "stage_counts": stage_drops,
        "target_status": target_status,
        "target_collection": target_collection,
        "new": new_items,
        "duplicates": duplicate_items,
        "invalid": invalid_items,
    }


def _queue_cdn_covers(
    db_path: Path | str | None,
    game_cover_pairs: list[tuple[int, str]],
) -> None:
    if os.environ.get("GAME_TRACKER_AUTO_FETCH_COVERS", "1") == "0" or not game_cover_pairs:
        return

    def _worker() -> None:
        for idx, (gid, image_id) in enumerate(game_cover_pairs):
            url = f"https://images.igdb.com/igdb/image/upload/t_cover_big/{image_id}.jpg"
            try:
                local_url = covers.download_and_cache_cover(url)
                covers._apply_cover_record(
                    db_path,
                    gid,
                    local_cover_url=local_url,
                    source="igdb",
                    external_id=None,
                )
            except Exception:
                continue
            if idx < len(game_cover_pairs) - 1:
                time.sleep(0.15)

    threading.Thread(target=_worker, daemon=True, name="scan-cover-fetch").start()


def _trim_scan_runs(conn, scan_id: int) -> None:
    conn.execute(
        """
        DELETE FROM scan_runs
        WHERE scan_id = ?
          AND id NOT IN (
              SELECT id FROM scan_runs
              WHERE scan_id = ?
              ORDER BY started_at DESC, id DESC
              LIMIT ?
          )
        """,
        (scan_id, scan_id, _MAX_RUN_HISTORY_PER_SCAN),
    )


def run_scan(
    scan_id: int,
    *,
    trigger: str = "manual",
    db_path: Path | str | None = None,
    today: date | None = None,
    now: datetime | None = None,
    client=None,
    _already_claimed: bool = False,
    _prior_last_run_at: str | None = None,
) -> dict[str, Any]:
    """Execute a saved scan atomically, recording run history and fetching covers in background."""
    igdb = _active_client(client)
    _require_configured(igdb)

    lock = _get_scan_lock(scan_id)
    if not lock.acquire(blocking=False):
        raise ScanAlreadyRunningError(f"Scan {scan_id} is already running.")

    try:
        run_dt = now if now is not None else datetime.now().astimezone()
        run_date = today or run_dt.astimezone().date()
        started_at = _now_local_iso(run_dt)

        with get_conn(db_path) as conn:
            scan_row = conn.execute(
                """
                SELECT s.*, c.slug AS collection_slug
                FROM scans s
                LEFT JOIN collections c ON c.id = s.target_collection_id
                WHERE s.id = ?
                """,
                (scan_id,),
            ).fetchone()
            if scan_row is None:
                raise LookupError(f"Scan {scan_id} not found.")

            scan_name = scan_row["name"]
            filters = ScanFilters.model_validate(json.loads(scan_row["filters"] or "{}"))
            target_status = scan_row["target_status"]
            target_col_slug = scan_row["collection_slug"]
            tag_existing = bool(scan_row["tag_existing_with_collection"])
            fetch_covers = bool(scan_row["fetch_covers"])

            cur = conn.execute(
                """
                INSERT INTO scan_runs (scan_id, trigger, started_at, status)
                VALUES (?, ?, ?, 'running')
                """,
                (scan_id, trigger, started_at),
            )
            run_id = int(cur.lastrowid)
            _trim_scan_runs(conn, scan_id)

        try:
            raw_rows = fetch_igdb_scan_rows(filters, run_date, client=igdb)
            mapped_rows, cover_ids_by_ext, stage_drops = _filter_and_map(
                raw_rows, filters, scan_name=scan_name, today=run_date
            )
            inserted_ids: list[int] = []
            with get_conn(db_path) as conn:
                imp = import_games(
                    conn,
                    mapped_rows,
                    default_source_batch=_format_batch_name(scan_name, run_date),
                    target_status=target_status,
                    target_collection=target_col_slug,
                    tag_existing_with_collection=tag_existing,
                    out_inserted_ids=inserted_ids,
                )
                finished_at = _now_local_iso()
                conn.execute(
                    """
                    UPDATE scan_runs
                    SET finished_at = ?,
                        status = 'ok',
                        fetched_count = ?,
                        matched_count = ?,
                        inserted = ?,
                        skipped_duplicates = ?,
                        errors = ?,
                        inserted_titles = ?
                    WHERE id = ?
                    """,
                    (
                        finished_at,
                        stage_drops["fetched"],
                        stage_drops["matched"],
                        imp["inserted"],
                        imp["skipped_duplicates"],
                        imp["errors"],
                        json.dumps(imp["inserted_titles"]),
                        run_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE scans
                    SET last_run_at = ?,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                    WHERE id = ?
                    """,
                    (started_at, scan_id),
                )
                run_record = dict(conn.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,)).fetchone())
                run_record["inserted_titles"] = json.loads(run_record["inserted_titles"] or "[]")

            if fetch_covers and inserted_ids:
                pairs: list[tuple[int, str]] = []
                with get_conn(db_path) as conn:
                    for gid in inserted_ids:
                        r = conn.execute("SELECT external_id FROM games WHERE id = ?", (gid,)).fetchone()
                        if r and r["external_id"] in cover_ids_by_ext:
                            pairs.append((gid, cover_ids_by_ext[r["external_id"]]))
                _queue_cdn_covers(db_path, pairs)

            return run_record
        except Exception as exc:
            finished_at = _now_local_iso()
            with get_conn(db_path) as conn:
                conn.execute(
                    """
                    UPDATE scan_runs
                    SET finished_at = ?,
                        status = 'error',
                        error_message = ?
                    WHERE id = ?
                    """,
                    (finished_at, str(exc), run_id),
                )
                if _already_claimed:
                    conn.execute(
                        "UPDATE scans SET last_run_at = ? WHERE id = ?",
                        (_prior_last_run_at, scan_id),
                    )
                run_record = dict(conn.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,)).fetchone())
                run_record["inserted_titles"] = json.loads(run_record["inserted_titles"] or "[]")
            return run_record
    finally:
        lock.release()


def export_scan_payload(
    scan_id: int,
    *,
    db_path: Path | str | None = None,
    today: date | None = None,
    client=None,
) -> dict[str, Any]:
    """Run a dry-run scan and format results in the weekly-scan JSON contract."""
    run_date = today or date.today()
    with get_conn(db_path) as conn:
        scan_row = conn.execute(
            """
            SELECT s.*, c.slug AS collection_slug
            FROM scans s
            LEFT JOIN collections c ON c.id = s.target_collection_id
            WHERE s.id = ?
            """,
            (scan_id,),
        ).fetchone()
        if scan_row is None:
            raise LookupError(f"Scan {scan_id} not found.")
        scan_name = scan_row["name"]
        filters = ScanFilters.model_validate(json.loads(scan_row["filters"] or "{}"))
        target_status = scan_row["target_status"]
        target_col_slug = scan_row["collection_slug"]

    raw_rows = fetch_igdb_scan_rows(filters, run_date, client=client)
    mapped_rows, _cover_ids, _stage_drops = _filter_and_map(
        raw_rows, filters, scan_name=scan_name, today=run_date
    )
    batch_name = _format_batch_name(scan_name, run_date)
    return {
        "schema_version": "1.0",
        "batch_name": batch_name,
        "source_batch": batch_name,
        "target_status": target_status,
        "target_collection": target_col_slug,
        "generated_at": _now_local_iso(),
        "sources": ["IGDB (https://www.igdb.com)"],
        "games": mapped_rows,
    }


# --- Scheduling ---


def is_scan_due(scan_row: dict[str, Any], now: datetime | None = None) -> bool:
    if not scan_row.get("enabled") or scan_row.get("schedule_days") is None:
        return False
    last_dt = _parse_iso_dt(scan_row.get("last_run_at"))
    if last_dt is None:
        return True
    ref = now if now is not None else datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return (ref - last_dt) >= timedelta(days=int(scan_row["schedule_days"]))


def run_due_scans(
    db_path: Path | str | None = None,
    *,
    now: datetime | None = None,
    client=None,
) -> list[dict[str, Any]]:
    """Atomically claim and run all due scheduled scans sequentially."""
    igdb = _active_client(client)
    if not igdb.is_configured():
        return []

    ref = now if now is not None else datetime.now().astimezone()
    claim_iso = _now_local_iso(ref)
    results: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        candidates = [
            dict(r)
            for r in conn.execute(
                "SELECT id, enabled, schedule_days, last_run_at FROM scans "
                "WHERE enabled = 1 AND schedule_days IS NOT NULL ORDER BY id ASC"
            ).fetchall()
        ]

    for cand in candidates:
        if not is_scan_due(cand, ref):
            continue
        prior = cand["last_run_at"]
        with get_conn(db_path) as conn:
            if prior is None:
                cur = conn.execute(
                    """
                    UPDATE scans SET last_run_at = ?
                    WHERE id = ? AND enabled = 1 AND schedule_days IS NOT NULL AND last_run_at IS NULL
                    """,
                    (claim_iso, cand["id"]),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE scans SET last_run_at = ?
                    WHERE id = ? AND enabled = 1 AND schedule_days IS NOT NULL AND last_run_at = ?
                    """,
                    (claim_iso, cand["id"], prior),
                )
            claimed = cur.rowcount == 1
        if not claimed:
            continue
        results.append(
            run_scan(
                int(cand["id"]),
                trigger="schedule",
                db_path=db_path,
                now=ref,
                client=igdb,
                _already_claimed=True,
                _prior_last_run_at=prior,
            )
        )
    return results


class ScanScheduler:
    """In-process hourly daemon thread running due scheduled scans."""

    def __init__(self, initial_delay: float = 30.0, interval: float = 3600.0) -> None:
        self._initial_delay = initial_delay
        self._interval = interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if os.environ.get("GAME_TRACKER_DISABLE_SCHEDULED_SCANS") == "1":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="scan-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        if self._stop_event.wait(self._initial_delay):
            return
        while not self._stop_event.is_set():
            try:
                run_due_scans()
            except Exception:
                pass
            if self._stop_event.wait(self._interval):
                return


scan_scheduler = ScanScheduler()


# --- CLI (`python -m app.scan`) ---


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run or inspect configured IGDB release scans.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="List saved scans.")
    group.add_argument("--scan", dest="scan_name", help="Run a saved scan by name.")
    group.add_argument("--due", action="store_true", help="Run all due scheduled scans.")
    parser.add_argument("--dry-run", action="store_true", help="Preview without importing.")
    parser.add_argument("--export", dest="export_path", help="Write weekly-scan JSON output to file (requires --scan --dry-run).")
    parser.add_argument("--db", dest="db_path", default=None, help="Override SQLite DB path.")
    args = parser.parse_args(argv)

    db_path = get_db_path(args.db_path)
    init_db(db_path)

    if args.list:
        with get_conn(db_path) as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM scans ORDER BY lower(name) ASC").fetchall()]
        if not rows:
            print("No scans configured.")
            return 0
        for r in rows:
            sched = f"every {r['schedule_days']}d" if r["schedule_days"] else "manual"
            due = "yes" if is_scan_due(r) else "no"
            print(f"{r['name']} | enabled={bool(r['enabled'])} | schedule={sched} | last_run={r['last_run_at'] or 'never'} | due={due}")
        return 0

    if not covers.igdb_client.is_configured():
        print("Error: IGDB credentials not configured (set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET).", file=sys.stderr)
        return 2

    if args.due:
        runs = run_due_scans(db_path)
        for r in runs:
            print(f"Scan #{r['scan_id']}: {r['status']} (inserted={r['inserted']}, dupes={r['skipped_duplicates']})")
        return 1 if any(r["status"] == "error" for r in runs) else 0

    # --scan NAME
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM scans WHERE lower(name) = lower(?)", (args.scan_name.strip(),)).fetchone()
    if row is None:
        print(f"Error: scan not found: {args.scan_name}", file=sys.stderr)
        return 2

    scan_id = int(row["id"])
    if args.dry_run:
        if args.export_path:
            payload = export_scan_payload(scan_id, db_path=db_path)
            Path(args.export_path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"Exported {len(payload['games'])} matched games to {args.export_path}")
            return 0
        filters = ScanFilters.model_validate(json.loads(row["filters"] or "{}"))
        prev = preview_scan(filters, scan_name=row["name"], target_status=row["target_status"], db_path=db_path)
        print(
            f"Preview '{row['name']}': fetched={prev['fetched_count']}, matched={prev['matched_count']}, "
            f"new={len(prev['new'])}, duplicates={len(prev['duplicates'])}, invalid={len(prev['invalid'])}"
        )
        return 0

    result = run_scan(scan_id, trigger="cli", db_path=db_path)
    print(
        f"Scan '{row['name']}': {result['status']} (inserted={result['inserted']}, "
        f"dupes={result['skipped_duplicates']}, errors={result['errors']})"
    )
    return 1 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
