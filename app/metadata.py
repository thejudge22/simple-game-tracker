"""Game metadata search service: IGDB primary, Wikipedia fallback, and local dedupe check."""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import covers
from app.db import clean_str, get_conn, normalize_title

PLATFORM_PRIORITY: tuple[str, ...] = (
    "Switch 2",
    "Switch",
    "PC",
    "Steam Deck",
    "PS5",
    "Xbox Series X|S",
    "PS4",
    "Xbox One",
    "Mac",
    "Linux",
    "3DS",
    "Wii U",
    "PS3",
    "Xbox 360",
    "DS",
    "PS Vita",
    "PSP",
    "Wii",
    "GameCube",
    "PS2",
    "Xbox",
    "GBA",
    "N64",
    "PS1",
    "Dreamcast",
    "Saturn",
    "GB/GBC",
    "SNES",
    "Genesis",
    "NES",
    "iOS",
    "Android",
)

_SOCIAL_HOSTS: frozenset[str] = frozenset(
    {
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "youtube.com",
        "youtu.be",
        "twitch.tv",
        "reddit.com",
        "discord.gg",
        "discord.com",
        "tiktok.com",
        "bsky.app",
        "fandom.com",
        "wikia.com",
    }
)

_STORE_AND_PLATFORM_HOSTS: frozenset[str] = frozenset(
    {
        "nintendo.com",
        "nintendo.co.uk",
        "nintendo.co.jp",
        "playstation.com",
        "store.playstation.com",
        "xbox.com",
        "store.steampowered.com",
        "gog.com",
        "epicgames.com",
    }
)

_WIKI_HOSTS: frozenset[str] = frozenset({"en.wikipedia.org", "en.m.wikipedia.org"})
_LEADING_YEAR_RE = re.compile(r"\b(19[7-9]\d|20[0-3]\d)\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _host_matches(hostname: str, domains: frozenset[str]) -> bool:
    host = hostname.lower().rstrip(".")
    return any(host == d or host.endswith(f".{d}") for d in domains)


def _valid_http_url(url: Any) -> str | None:
    cleaned = clean_str(url) if isinstance(url, str) else None
    if not cleaned:
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    return cleaned


def _ts_to_iso(ts: Any) -> str | None:
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _rd_platform_id(rd: dict[str, Any]) -> int | None:
    plat = rd.get("platform")
    if isinstance(plat, dict):
        pid = plat.get("id")
        return int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
    if isinstance(plat, int) and not isinstance(plat, bool):
        return plat
    return None


def map_igdb_platforms(platform_ids: set[int], preferred_platform: str | None = None) -> str | None:
    """Map IGDB platform IDs to one of the tracker's canonical platform labels."""
    if not platform_ids:
        return None

    has_switch = 130 in platform_ids
    has_switch2 = 508 in platform_ids

    if preferred_platform:
        pref_ids = covers.PLATFORM_TO_IGDB_IDS.get(preferred_platform, set())
        if pref_ids and (platform_ids & pref_ids):
            if preferred_platform == "Switch / Switch 2":
                return "Switch / Switch 2"
            return preferred_platform

    if has_switch and has_switch2:
        return "Switch / Switch 2"

    for plat in PLATFORM_PRIORITY:
        if platform_ids & covers.PLATFORM_TO_IGDB_IDS[plat]:
            return plat

    return "Other"


def extract_igdb_release_date(row: dict[str, Any], mapped_platform: str | None) -> str | None:
    """Pick the earliest release date for the mapped platform, with fallbacks."""
    release_dates = [rd for rd in (row.get("release_dates") or []) if isinstance(rd, dict)]

    target_ids = covers.PLATFORM_TO_IGDB_IDS.get(mapped_platform or "", set())
    if target_ids:
        matched_ts: list[float] = []
        for rd in release_dates:
            if _rd_platform_id(rd) in target_ids:
                ts = rd.get("date")
                if isinstance(ts, (int, float)) and not isinstance(ts, bool):
                    matched_ts.append(float(ts))
        if matched_ts:
            iso = _ts_to_iso(min(matched_ts))
            if iso:
                return iso

    fallback_iso = _ts_to_iso(row.get("first_release_date"))
    if fallback_iso:
        return fallback_iso

    matched_rds = [rd for rd in release_dates if target_ids and _rd_platform_id(rd) in target_ids]
    tbd_pool = matched_rds if matched_rds else release_dates
    for rd in tbd_pool:
        if str(rd.get("human") or "").strip().upper() == "TBD":
            return "TBD"

    return None


def extract_igdb_genre_tags(row: dict[str, Any], max_genres: int = 3) -> str | None:
    """Join up to max_genres unique IGDB genre names with ' / '."""
    seen: set[str] = set()
    tags: list[str] = []
    for g in row.get("genres") or []:
        if not isinstance(g, dict):
            continue
        name = clean_str(g.get("name"))
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        tags.append(name)
        if len(tags) >= max_genres:
            break
    return " / ".join(tags) if tags else None


def trim_summary(text: str | None, max_chars: int = 260) -> str | None:
    """Trim a summary to 1-2 clean sentences within max_chars."""
    if not text:
        return None
    cleaned = " ".join(str(text).split())
    if not cleaned:
        return None
    if len(cleaned) <= max_chars:
        return cleaned

    sentences = _SENTENCE_SPLIT_RE.split(cleaned)
    if sentences and len(sentences[0]) <= max_chars:
        if len(sentences) >= 2 and len(sentences[0]) + 1 + len(sentences[1]) <= max_chars:
            return f"{sentences[0]} {sentences[1]}"
        return sentences[0]

    cut = cleaned[: max_chars - 1]
    space_idx = cut.rfind(" ")
    if space_idx > max_chars // 2:
        cut = cut[:space_idx]
    cut = cut.rstrip(" ,;:-")
    return f"{cut}…"


def select_igdb_link(row: dict[str, Any]) -> str | None:
    """Choose the best reference link: Wikipedia > Nintendo > official > IGDB > fallback."""
    website_urls: list[tuple[str, str]] = []
    for w in row.get("websites") or []:
        if not isinstance(w, dict):
            continue
        valid = _valid_http_url(w.get("url"))
        if not valid:
            continue
        host = (urllib.parse.urlparse(valid).hostname or "").lower()
        website_urls.append((host, valid))

    for host, url in website_urls:
        if host in _WIKI_HOSTS:
            return url

    for host, url in website_urls:
        if _host_matches(host, _STORE_AND_PLATFORM_HOSTS):
            return url

    for host, url in website_urls:
        if not _host_matches(host, _SOCIAL_HOSTS):
            return url

    igdb_url = _valid_http_url(row.get("url"))
    if igdb_url:
        return igdb_url

    if website_urls:
        return website_urls[0][1]

    return None


def search_igdb_metadata(
    query: str,
    platform: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Query IGDB for full game metadata (including titles without cover art)."""
    q = clean_str(query)
    if not q or not covers.igdb_client.is_configured():
        return []

    def _run(term: str) -> list[dict[str, Any]]:
        escaped = covers._escape_apicalypse(term)
        body_str = (
            f'search "{escaped}"; '
            "fields id,name,first_release_date,release_dates.date,release_dates.platform,"
            "release_dates.human,platforms.id,platforms.name,genres.name,summary,url,"
            "websites.url,cover.image_id,game_type; "
            "limit 15;"
        )
        return covers.igdb_client.query_games(body_str)

    rows = _run(q)
    if not rows:
        stripped = covers._strip_edition_suffix(q)
        if stripped.lower() != q.lower():
            rows = _run(stripped)

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue

        raw_platforms = row.get("platforms") or []
        p_ids: set[int] = set()
        p_names: list[str] = []
        for p in raw_platforms:
            if isinstance(p, dict):
                pid = p.get("id")
                if isinstance(pid, int) and not isinstance(pid, bool):
                    p_ids.add(pid)
                if p.get("name"):
                    p_names.append(str(p["name"]))

        mapped_platform = map_igdb_platforms(p_ids, preferred_platform=platform)
        release_date = extract_igdb_release_date(row, mapped_platform)

        year: str | None = None
        if release_date and len(release_date) >= 4 and release_date[:4].isdigit():
            year = release_date[:4]
        else:
            first_iso = _ts_to_iso(row.get("first_release_date"))
            if first_iso:
                year = first_iso[:4]

        cover = row.get("cover") if isinstance(row.get("cover"), dict) else {}
        image_id = cover.get("image_id") if cover else None
        cover_preview_url = (
            f"https://images.igdb.com/igdb/image/upload/t_cover_big/{image_id}.jpg"
            if image_id
            else None
        )
        cover_image_url = (
            f"https://images.igdb.com/igdb/image/upload/t_cover_big_2x/{image_id}.jpg"
            if image_id
            else None
        )

        game_type = row.get("game_type", row.get("category"))
        score = covers._score_candidate(
            q,
            name,
            platform,
            p_ids,
            game_type if isinstance(game_type, int) else None,
        )
        if image_id:
            score += 2.0

        candidate = {
            "title": name,
            "platform": mapped_platform,
            "platforms": p_names,
            "release_date": release_date,
            "year": year,
            "genre_tags": extract_igdb_genre_tags(row),
            "notes": trim_summary(row.get("summary")),
            "link": select_igdb_link(row),
            "cover_preview_url": cover_preview_url,
            "cover_image_url": cover_image_url,
            "external_source": "igdb",
            "external_id": str(row.get("id") or ""),
            "existing_game": None,
        }
        scored.append((score, candidate))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [c for _s, c in scored[: max(1, limit)]]


def _fetch_wikipedia_metadata_summary(slug: str) -> dict[str, Any] | None:
    encoded = urllib.parse.quote(slug, safe="")
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{encoded}"
    status, _ct, body = covers.http_request(
        url,
        headers={"Accept": "application/json"},
        timeout=8.0,
        max_bytes=128 * 1024,
    )
    if status >= 400:
        return None
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or data.get("type") == "disambiguation":
        return None

    title = str(data.get("title") or slug.replace("_", " ")).strip()
    if not title:
        return None

    orig = data.get("originalimage")
    thumb = data.get("thumbnail")
    cover_image_url: str | None = None
    if isinstance(orig, dict) and covers._is_usable_image_url(orig.get("source")):
        cover_image_url = orig["source"]
    elif isinstance(thumb, dict) and covers._is_usable_image_url(thumb.get("source")):
        cover_image_url = thumb["source"]

    cover_preview_url = (
        thumb["source"]
        if isinstance(thumb, dict) and covers._is_usable_image_url(thumb.get("source"))
        else cover_image_url
    )

    desktop_url = None
    content_urls = data.get("content_urls")
    if isinstance(content_urls, dict) and isinstance(content_urls.get("desktop"), dict):
        desktop_url = _valid_http_url(content_urls["desktop"].get("page"))
    link = desktop_url or f"https://en.wikipedia.org/wiki/{encoded}"

    description = str(data.get("description") or "").strip()
    year_match = _LEADING_YEAR_RE.search(description) if description else None
    year = year_match.group(1) if year_match else None

    notes = trim_summary(data.get("extract") or description or None)

    return {
        "title": title,
        "platform": None,
        "platforms": [],
        "release_date": year,
        "year": year,
        "genre_tags": None,
        "notes": notes,
        "link": link,
        "cover_preview_url": cover_preview_url,
        "cover_image_url": cover_image_url,
        "external_source": "wikipedia",
        "external_id": slug,
        "existing_game": None,
    }


def search_wikipedia_metadata(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Search Wikipedia REST summary API for game metadata (no API key required)."""
    q = clean_str(query)
    if not q:
        return []

    candidates: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    for search_term in (f"{q} video game", q):
        if len(candidates) >= limit:
            break
        params = urllib.parse.urlencode(
            {"action": "opensearch", "search": search_term, "limit": str(limit), "format": "json"}
        )
        try:
            status, _ct, body = covers.http_request(
                f"https://en.wikipedia.org/w/api.php?{params}",
                headers={"Accept": "application/json"},
                timeout=8.0,
                max_bytes=128 * 1024,
            )
            if status >= 400:
                continue
            parsed = json.loads(body.decode("utf-8"))
            urls = parsed[3] if isinstance(parsed, list) and len(parsed) >= 4 else []
            for u in urls:
                if len(candidates) >= limit:
                    break
                slug = covers._extract_wiki_slug(u)
                if not slug or slug.lower() in seen_slugs:
                    continue
                seen_slugs.add(slug.lower())
                try:
                    cand = _fetch_wikipedia_metadata_summary(slug)
                except Exception:
                    cand = None
                if cand is not None:
                    candidates.append(cand)
        except Exception:
            continue

    return candidates


def _attach_existing_games(
    candidates: list[dict[str, Any]],
    db_path: Path | str | None,
) -> None:
    if not candidates:
        return
    norm_titles = list({normalize_title(c["title"]) for c in candidates if c.get("title")})
    if not norm_titles:
        return

    placeholders = ",".join("?" for _ in norm_titles)
    existing_by_norm: dict[str, dict[str, Any]] = {}
    ignored_by_norm: dict[str, dict[str, Any]] = {}
    ignored_by_ext: dict[tuple[str, str], dict[str, Any]] = {}
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, title, status, edition_key, normalized_title
            FROM games
            WHERE normalized_title IN ({placeholders})
            ORDER BY CASE WHEN edition_key = '' THEN 0 ELSE 1 END, id ASC
            """,
            norm_titles,
        ).fetchall()
        for r in rows:
            nt = r["normalized_title"]
            if nt not in existing_by_norm:
                existing_by_norm[nt] = {
                    "id": r["id"],
                    "title": r["title"],
                    "status": r["status"],
                }

        ig_rows = conn.execute(
            f"""
            SELECT id, title, normalized_title, edition_key, external_source, external_id
            FROM ignored_games
            WHERE normalized_title IN ({placeholders})
            ORDER BY CASE WHEN edition_key = '' THEN 0 ELSE 1 END, id ASC
            """,
            norm_titles,
        ).fetchall()
        for r in ig_rows:
            nt = r["normalized_title"]
            entry = {
                "id": None,
                "ignored_id": r["id"],
                "title": r["title"],
                "status": "skipped",
            }
            if nt not in ignored_by_norm:
                ignored_by_norm[nt] = entry
            if r["external_source"] and r["external_id"]:
                ignored_by_ext[(r["external_source"], r["external_id"])] = entry

        ext_pairs = list(
            {
                (str(c["external_source"]), str(c["external_id"]))
                for c in candidates
                if c.get("external_source") and c.get("external_id")
            }
        )
        for src, eid in ext_pairs:
            if (src, eid) in ignored_by_ext:
                continue
            r = conn.execute(
                "SELECT id, title FROM ignored_games WHERE external_source = ? AND external_id = ?",
                (src, eid),
            ).fetchone()
            if r is not None:
                ignored_by_ext[(src, eid)] = {
                    "id": None,
                    "ignored_id": r["id"],
                    "title": r["title"],
                    "status": "skipped",
                }

    for cand in candidates:
        nt = normalize_title(cand.get("title") or "")
        ext_key = (str(cand.get("external_source") or ""), str(cand.get("external_id") or ""))
        if nt in existing_by_norm:
            cand["existing_game"] = existing_by_norm[nt]
        elif ext_key[0] and ext_key[1] and ext_key in ignored_by_ext:
            cand["existing_game"] = ignored_by_ext[ext_key]
        else:
            cand["existing_game"] = ignored_by_norm.get(nt)


def search_game_metadata(
    query: str,
    *,
    platform: str | None = None,
    limit: int = 8,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Search IGDB (primary) and Wikipedia (fallback), annotating matches already in SQLite."""
    igdb_configured = covers.igdb_client.is_configured()
    candidates: list[dict[str, Any]] = []
    seen_ext: set[tuple[str, str]] = set()
    igdb_norm_titles: set[str] = set()
    max_limit = max(1, limit)

    def _add(cand: dict[str, Any], *, is_wiki: bool = False) -> None:
        if len(candidates) >= max_limit:
            return
        ext_key = (str(cand.get("external_source") or ""), str(cand.get("external_id") or ""))
        if ext_key[1] and ext_key in seen_ext:
            return
        nt = normalize_title(cand.get("title") or "")
        if is_wiki and nt in igdb_norm_titles:
            return
        if ext_key[1]:
            seen_ext.add(ext_key)
        if not is_wiki and nt:
            igdb_norm_titles.add(nt)
        candidates.append(cand)

    if igdb_configured:
        try:
            for cand in search_igdb_metadata(query, platform=platform, limit=max_limit):
                _add(cand, is_wiki=False)
        except Exception:
            pass

    if len(candidates) < 3:
        for cand in search_wikipedia_metadata(query, limit=min(3, max_limit)):
            _add(cand, is_wiki=True)

    _attach_existing_games(candidates, db_path)

    return {"igdb_configured": igdb_configured, "candidates": candidates}
