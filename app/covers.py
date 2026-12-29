"""Hybrid game cover service: local cache, IGDB client, keyless fallbacks, and backfill worker."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from app.db import PROJECT_ROOT, clean_str, fetch_game_dict, get_conn, normalize_title

DEFAULT_COVERS_DIR = PROJECT_ROOT / "data" / "covers"
LOCAL_COVER_PREFIX = "/covers/"
LOCAL_COVER_RE = re.compile(r"^[a-f0-9]{16}\.(jpg|png|webp|gif)$")
MAX_COVER_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_HTML_BYTES = 256 * 1024  # 256 KB
USER_AGENT = "SimpleGameTracker/1.0 (local game library)"


def get_user_agent() -> str:
    """Return HTTP User-Agent string honoring optional env overrides."""
    explicit = clean_str(os.environ.get("GAME_TRACKER_USER_AGENT"))
    if explicit:
        return explicit
    repo_url = clean_str(os.environ.get("GAME_TRACKER_REPO_URL"))
    if repo_url:
        return f"SimpleGameTracker/1.0 (+{repo_url})"
    return USER_AGENT


ALLOWED_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}

PLATFORM_TO_IGDB_IDS: dict[str, set[int]] = {
    # PC & Handheld PC
    "PC": {6},
    "Mac": {14},
    "Linux": {3},
    "Steam Deck": {6, 3},
    # Nintendo
    "NES": {18},
    "SNES": {19},
    "N64": {4},
    "GameCube": {21},
    "Wii": {5},
    "Wii U": {41},
    "GB/GBC": {33, 22},
    "GBA": {24},
    "DS": {20},
    "3DS": {37},
    "Switch": {130},
    "Switch 2": {508},
    "Switch / Switch 2": {130, 508},
    # PlayStation
    "PS1": {7},
    "PS2": {8},
    "PS3": {9},
    "PS4": {48},
    "PS5": {167},
    "PSP": {38},
    "PS Vita": {46},
    # Xbox
    "Xbox": {11},
    "Xbox 360": {12},
    "Xbox One": {49},
    "Xbox Series X|S": {169},
    # Sega & Mobile
    "Genesis": {29},
    "Saturn": {32},
    "Dreamcast": {23},
    "iOS": {39},
    "Android": {34},
}

ALL_KNOWN_IGDB_IDS: set[int] = set().union(*PLATFORM_TO_IGDB_IDS.values())
ALL_NINTENDO_IGDB_IDS: set[int] = ALL_KNOWN_IGDB_IDS

_EDITION_SUFFIX_RE = re.compile(
    r"\s*(?:[-–—:]\s*)?(?:"
    r"definitive edition|switch 2 edition|nintendo switch 2 edition|"
    r"deluxe edition|complete edition|remastered|hd remaster|hd|"
    r"special edition|collector'?s edition|game of the year edition"
    r")\s*$",
    re.IGNORECASE,
)

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_SKIP_OG_HINTS = ("favicon", "sprite", "placeholder", "default-share", "blank.")


# --- HTTP Transport (easily monkeypatched in tests) ---


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 12.0,
    max_bytes: int = MAX_COVER_BYTES + 1,
) -> tuple[int, str, bytes]:
    """Perform an HTTP(S) request via stdlib urllib and return (status, content_type, body)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")

    req_headers = {"User-Agent": get_user_agent()}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        content_type = resp.headers.get("Content-Type", "")
        body = resp.read(max_bytes)
        return int(status), content_type, body


# --- Local Cover Cache Helpers ---


def get_covers_dir(covers_dir: Path | str | None = None) -> Path:
    """Resolve the active local cover cache directory."""
    if covers_dir is not None:
        return Path(covers_dir)
    env_dir = os.environ.get("GAME_TRACKER_COVERS_DIR")
    if env_dir:
        return Path(env_dir)
    return DEFAULT_COVERS_DIR


def validate_local_cover_filename(filename: str) -> str | None:
    """Return filename if it strictly matches the safe hashed cover naming format."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    return filename if LOCAL_COVER_RE.match(filename) else None


def is_local_cover_url(cover_url: str | None) -> bool:
    """Return True if cover_url references a valid local cached cover file."""
    if not cover_url or not cover_url.startswith(LOCAL_COVER_PREFIX):
        return False
    filename = cover_url[len(LOCAL_COVER_PREFIX) :]
    return validate_local_cover_filename(filename) is not None


def detect_image_ext(data: bytes, content_type: str | None = None) -> str | None:
    """Detect safe raster image extension via magic bytes (rejects SVG/HTML/unknown)."""
    if not data or len(data) < 12:
        return None

    detected: str | None = None
    if data[:3] == b"\xff\xd8\xff":
        detected = "jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        detected = "png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        detected = "webp"
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        detected = "gif"

    if detected is None:
        return None

    # Validate MIME hint if present (must not explicitly declare SVG/HTML/XML)
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime in {"image/svg+xml", "text/html", "application/xhtml+xml", "text/xml"}:
            return None
        if mime in ALLOWED_MIME_TO_EXT:
            return ALLOWED_MIME_TO_EXT[mime] if ALLOWED_MIME_TO_EXT[mime] == detected else detected

    return detected


def save_cover_bytes(
    data: bytes,
    content_type: str | None = None,
    covers_dir: Path | str | None = None,
) -> str:
    """Validate and atomically store cover image bytes, returning '/covers/<hash>.<ext>'."""
    if not data:
        raise ValueError("Image data is empty.")
    if len(data) > MAX_COVER_BYTES:
        raise ValueError(f"Image exceeds maximum allowed size ({MAX_COVER_BYTES // (1024 * 1024)} MB).")

    ext = detect_image_ext(data, content_type)
    if ext is None:
        raise ValueError("Unsupported or invalid image format. Allowed: JPEG, PNG, WebP, GIF.")

    digest = hashlib.sha256(data).hexdigest()[:16]
    filename = f"{digest}.{ext}"

    target_dir = get_covers_dir(covers_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / filename

    if not final_path.exists():
        fd, tmp_name = tempfile.mkstemp(prefix=".cover-", suffix=f".{ext}", dir=str(target_dir))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp_name, final_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    return f"{LOCAL_COVER_PREFIX}{filename}"


def download_and_cache_cover(
    image_url: str,
    covers_dir: Path | str | None = None,
    timeout: float = 12.0,
) -> str:
    """Download a remote http(s) cover image and store it in the local cache."""
    url = clean_str(image_url)
    if not url:
        raise ValueError("Image URL is empty.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Cover URL must start with http:// or https://.")

    status, content_type, body = http_request(
        url,
        timeout=timeout,
        max_bytes=MAX_COVER_BYTES + 1,
    )
    if status >= 400:
        raise ValueError(f"Failed to download image (HTTP {status}).")
    if len(body) > MAX_COVER_BYTES:
        raise ValueError(f"Remote image exceeds {MAX_COVER_BYTES // (1024 * 1024)} MB limit.")

    return save_cover_bytes(body, content_type=content_type, covers_dir=covers_dir)


def delete_unused_cover_file(
    conn: sqlite3.Connection,
    cover_url: str | None,
    *,
    exclude_game_id: int | None = None,
    covers_dir: Path | str | None = None,
) -> bool:
    """Delete a local cached cover file if no games row still references it."""
    if not is_local_cover_url(cover_url):
        return False
    assert cover_url is not None
    filename = cover_url[len(LOCAL_COVER_PREFIX) :]

    if exclude_game_id is not None:
        ref_count = conn.execute(
            "SELECT COUNT(*) FROM games WHERE cover_url = ? AND id != ?",
            (cover_url, exclude_game_id),
        ).fetchone()[0]
    else:
        ref_count = conn.execute(
            "SELECT COUNT(*) FROM games WHERE cover_url = ?",
            (cover_url,),
        ).fetchone()[0]

    if ref_count > 0:
        return False

    base_dir = get_covers_dir(covers_dir).resolve()
    target_path = (base_dir / filename).resolve()
    if base_dir not in target_path.parents:
        return False
    if target_path.exists():
        try:
            target_path.unlink()
            return True
        except OSError:
            return False
    return False


# --- Title Scoring Helpers ---


def _title_tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_SPLIT_RE.split(text.lower()) if tok}


def _strip_edition_suffix(title: str) -> str:
    stripped = _EDITION_SUFFIX_RE.sub("", title.strip()).strip()
    return stripped if stripped else title.strip()


def _escape_apicalypse(query: str) -> str:
    return query.replace("\\", "\\\\").replace('"', '\\"')


def _score_candidate(
    query: str,
    candidate_title: str,
    platform: str | None,
    platform_ids: set[int],
    category: int | None,
) -> float:
    norm_q = normalize_title(query)
    norm_c = normalize_title(candidate_title)
    score = 0.0

    if norm_q and norm_c == norm_q:
        score += 100.0
    elif norm_q and (norm_c.startswith(norm_q) or norm_q in norm_c):
        score += 40.0

    q_tokens = _title_tokens(norm_q)
    c_tokens = _title_tokens(norm_c)
    if q_tokens and c_tokens:
        union = len(q_tokens | c_tokens)
        if union > 0:
            score += 40.0 * (len(q_tokens & c_tokens) / union)

    preferred_ids = PLATFORM_TO_IGDB_IDS.get(platform or "", set())
    if preferred_ids and (platform_ids & preferred_ids):
        score += 25.0
    elif platform_ids & ALL_KNOWN_IGDB_IDS:
        score += 10.0

    if category == 0:
        score += 8.0

    return score


# --- IGDB Rate Limiter & Client ---


class _IGDBRateLimiter:
    """Process-wide thread-safe rate limiter keeping IGDB requests <= 3 req/s."""

    def __init__(
        self,
        min_interval: float = 1.0 / 3.0,
        *,
        clock=time.monotonic,
        sleeper=time.sleep,
    ) -> None:
        self._min_interval = min_interval
        self.clock = clock
        self.sleeper = sleeper
        self._lock = threading.Lock()
        self._last_request_at: float | None = None

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            if self._last_request_at is None:
                self._last_request_at = now
                return
            next_allowed = self._last_request_at + self._min_interval
            if next_allowed <= now:
                self._last_request_at = now
                return
            delay = next_allowed - now
            self._last_request_at = next_allowed
        self.sleeper(delay)


_igdb_rate_limiter = _IGDBRateLimiter()
_IGDB_429_BACKOFFS: tuple[float, ...] = (1.0, 2.0, 4.0)


class IGDBClient:
    """Thread-safe Twitch OAuth + IGDB v4 API client with shared rate limiting."""

    API_BASE = "https://api.igdb.com/v4"
    TOKEN_URL = "https://id.twitch.tv/oauth2/token"
    GAMES_URL = "https://api.igdb.com/v4/games"

    def __init__(self, client_id: str | None = None, client_secret: str | None = None) -> None:
        self._explicit_client_id = client_id
        self._explicit_client_secret = client_secret
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    @property
    def client_id(self) -> str:
        val = self._explicit_client_id if self._explicit_client_id is not None else os.environ.get("IGDB_CLIENT_ID", "")
        return val.strip()

    @property
    def client_secret(self) -> str:
        val = (
            self._explicit_client_secret
            if self._explicit_client_secret is not None
            else os.environ.get("IGDB_CLIENT_SECRET", "")
        )
        return val.strip()

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _get_access_token(self) -> str:
        with self._lock:
            now = time.monotonic()
            if self._token and now < (self._token_expires_at - 60.0):
                return self._token

            params = urllib.parse.urlencode(
                {
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials",
                }
            ).encode("utf-8")

            status, _ct, body = http_request(
                self.TOKEN_URL,
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data=params,
                timeout=12.0,
                max_bytes=64 * 1024,
            )
            if status >= 400:
                raise RuntimeError(f"Twitch OAuth failed (HTTP {status}).")

            payload = json.loads(body.decode("utf-8"))
            token = payload.get("access_token")
            expires_in = float(payload.get("expires_in", 3600))
            if not token:
                raise RuntimeError("Twitch OAuth response missing access_token.")

            self._token = str(token)
            self._token_expires_at = time.monotonic() + max(expires_in, 120.0)
            return self._token

    def query_endpoint(self, endpoint: str, body_str: str) -> list[dict[str, Any]]:
        """Execute an Apicalypse query against any IGDB v4 endpoint with cached OAuth token."""
        token = self._get_access_token()
        return self._post(endpoint, body_str, token)

    def query_games(self, body_str: str) -> list[dict[str, Any]]:
        """Execute an Apicalypse query against IGDB /v4/games with cached OAuth token."""
        return self.query_endpoint("games", body_str)

    def _post(self, endpoint: str, body_str: str, token: str) -> list[dict[str, Any]]:
        ep = endpoint.strip("/")
        url = f"{self.API_BASE}/{ep}"
        headers = {
            "Client-ID": self.client_id,
            "Authorization": f"Bearer {token}",
            "Content-Type": "text/plain",
            "Accept": "application/json",
        }
        payload_bytes = body_str.encode("utf-8")

        for attempt in range(len(_IGDB_429_BACKOFFS) + 1):
            _igdb_rate_limiter.wait()
            try:
                status, _ct, resp_body = http_request(
                    url,
                    method="POST",
                    headers=headers,
                    data=payload_bytes,
                    timeout=15.0,
                    max_bytes=4 * 1024 * 1024,
                )
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < len(_IGDB_429_BACKOFFS):
                    _igdb_rate_limiter.sleeper(_IGDB_429_BACKOFFS[attempt])
                    continue
                raise RuntimeError(f"IGDB request failed (HTTP {exc.code}).") from exc

            if status == 429:
                if attempt < len(_IGDB_429_BACKOFFS):
                    _igdb_rate_limiter.sleeper(_IGDB_429_BACKOFFS[attempt])
                    continue
                raise RuntimeError("IGDB rate limit exceeded (HTTP 429).")
            if status >= 400:
                raise RuntimeError(f"IGDB request failed (HTTP {status}).")

            data = json.loads(resp_body.decode("utf-8"))
            return data if isinstance(data, list) else []

        raise RuntimeError("IGDB rate limit exceeded (HTTP 429).")

    def _post_games_query(self, body_str: str, token: str) -> list[dict[str, Any]]:
        return self._post("games", body_str, token)

    def _query_raw(self, query_text: str, token: str) -> list[dict[str, Any]]:
        escaped = _escape_apicalypse(query_text)
        body_str = (
            f'search "{escaped}"; '
            "fields id,name,first_release_date,platforms.id,platforms.name,cover.image_id,game_type; "
            "where cover != null; "
            "limit 15;"
        )
        return self._post("games", body_str, token)

    def search(self, query: str, platform: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
        q = clean_str(query)
        if not q or not self.is_configured():
            return []

        token = self._get_access_token()
        rows = self._query_raw(q, token)

        if not rows:
            stripped = _strip_edition_suffix(q)
            if stripped.lower() != q.lower():
                rows = self._query_raw(stripped, token)

        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            cover = row.get("cover") or {}
            image_id = cover.get("image_id")
            if not image_id:
                continue

            name = str(row.get("name") or "").strip()
            if not name:
                continue

            raw_platforms = row.get("platforms") or []
            p_ids: set[int] = set()
            p_names: list[str] = []
            for p in raw_platforms:
                if isinstance(p, dict):
                    if p.get("id") is not None:
                        p_ids.add(int(p["id"]))
                    if p.get("name"):
                        p_names.append(str(p["name"]))

            year: str | None = None
            ts = row.get("first_release_date")
            if isinstance(ts, (int, float)):
                try:
                    year = str(datetime.fromtimestamp(ts, tz=timezone.utc).year)
                except (OverflowError, OSError, ValueError):
                    year = None

            game_type = row.get("game_type", row.get("category"))
            score = _score_candidate(q, name, platform, p_ids, game_type if isinstance(game_type, int) else None)
            candidate = {
                "title": name,
                "year": year,
                "platforms": p_names,
                "preview_url": f"https://images.igdb.com/igdb/image/upload/t_cover_big/{image_id}.jpg",
                "image_url": f"https://images.igdb.com/igdb/image/upload/t_cover_big_2x/{image_id}.jpg",
                "external_source": "igdb",
                "external_id": str(row.get("id") or image_id),
            }
            scored.append((score, candidate))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [c for _s, c in scored[: max(1, limit)]]


igdb_client = IGDBClient()


# --- Keyless Fallbacks: Wikipedia & Open Graph ---


def _extract_wiki_slug(link: str | None) -> str | None:
    if not link:
        return None
    try:
        parsed = urllib.parse.urlparse(link.strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    if host not in {"en.wikipedia.org", "en.m.wikipedia.org"}:
        return None
    if not parsed.path.startswith("/wiki/"):
        return None
    slug = parsed.path[len("/wiki/") :].strip()
    return urllib.parse.unquote(slug) if slug else None


def _is_usable_image_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    low = url.strip().lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False
    path = urllib.parse.urlparse(low).path
    if path.endswith(".svg") or path.endswith(".svg.png") and "logo" in path:
        return False
    return True


def _fetch_wikipedia_summary(slug: str) -> dict[str, Any] | None:
    encoded = urllib.parse.quote(slug, safe="")
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{encoded}"
    status, _ct, body = http_request(
        url,
        headers={"Accept": "application/json"},
        timeout=8.0,
        max_bytes=128 * 1024,
    )
    if status >= 400:
        return None
    data = json.loads(body.decode("utf-8"))
    if data.get("type") == "disambiguation":
        return None

    img_url = None
    orig = data.get("originalimage")
    thumb = data.get("thumbnail")
    if isinstance(orig, dict) and _is_usable_image_url(orig.get("source")):
        img_url = orig["source"]
    elif isinstance(thumb, dict) and _is_usable_image_url(thumb.get("source")):
        img_url = thumb["source"]

    if not img_url:
        return None

    preview_url = (
        thumb["source"]
        if isinstance(thumb, dict) and _is_usable_image_url(thumb.get("source"))
        else img_url
    )
    return {
        "title": str(data.get("title") or slug.replace("_", " ")),
        "year": None,
        "platforms": [],
        "preview_url": preview_url,
        "image_url": img_url,
        "external_source": "wikipedia",
        "external_id": slug,
    }


def search_wikipedia_cover(title: str, link: str | None = None, limit: int = 3) -> list[dict[str, Any]]:
    """Find candidate cover images from Wikipedia REST summary API (no API key required)."""
    candidates: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    def try_slug(slug: str) -> None:
        if not slug or slug.lower() in seen_slugs or len(candidates) >= limit:
            return
        seen_slugs.add(slug.lower())
        try:
            cand = _fetch_wikipedia_summary(slug)
        except Exception:
            cand = None
        if cand is not None:
            candidates.append(cand)

    link_slug = _extract_wiki_slug(link)
    if link_slug:
        try_slug(link_slug)

    q = clean_str(title)
    if q and len(candidates) < limit:
        for search_term in (f"{q} video game", q):
            if len(candidates) >= limit:
                break
            params = urllib.parse.urlencode(
                {"action": "opensearch", "search": search_term, "limit": str(limit), "format": "json"}
            )
            try:
                status, _ct, body = http_request(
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
                    s = _extract_wiki_slug(u)
                    if s:
                        try_slug(s)
            except Exception:
                continue

    return candidates


class _OGImageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.og_image: str | None = None
        self.twitter_image: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        prop = attr_map.get("property", "").lower()
        name = attr_map.get("name", "").lower()
        content = attr_map.get("content", "").strip()
        if not content:
            return
        if prop in {"og:image", "og:image:secure_url"} and not self.og_image:
            self.og_image = content
        elif name in {"twitter:image", "twitter:image:src"} and not self.twitter_image:
            self.twitter_image = content


def extract_opengraph_image(link: str | None) -> dict[str, Any] | None:
    """Extract an og:image / twitter:image candidate from a game's external link."""
    url = clean_str(link)
    if not url or _extract_wiki_slug(url):
        return None
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None

    try:
        status, content_type, body = http_request(
            url,
            headers={"Accept": "text/html,application/xhtml+xml"},
            timeout=6.0,
            max_bytes=MAX_HTML_BYTES,
        )
    except Exception:
        return None

    if status >= 400:
        return None
    if content_type and "html" not in content_type.lower():
        return None

    parser = _OGImageParser()
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
    except Exception:
        return None

    raw_img = parser.og_image or parser.twitter_image
    if not raw_img:
        return None
    resolved = urllib.parse.urljoin(url, raw_img)
    low = resolved.lower()
    if not _is_usable_image_url(resolved):
        return None
    if any(hint in low for hint in _SKIP_OG_HINTS):
        return None

    return {
        "title": parsed.hostname or "Web link",
        "year": None,
        "platforms": [],
        "preview_url": resolved,
        "image_url": resolved,
        "external_source": "opengraph",
        "external_id": url,
    }


# --- Unified Search & Single-Game Fetch ---


def search_cover_candidates(
    query: str,
    platform: str | None = None,
    link: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Search IGDB (when configured) and supplement with Wikipedia candidates."""
    igdb_configured = igdb_client.is_configured()
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def add_candidate(cand: dict[str, Any]) -> None:
        key = (cand.get("image_url") or "").strip().lower()
        if not key or key in seen_urls or len(candidates) >= limit:
            return
        seen_urls.add(key)
        candidates.append(cand)

    if igdb_configured:
        try:
            for cand in igdb_client.search(query, platform=platform, limit=limit):
                add_candidate(cand)
        except Exception:
            pass

    if len(candidates) < 3:
        for cand in search_wikipedia_cover(query, link=link, limit=3):
            add_candidate(cand)

    return {"igdb_configured": igdb_configured, "candidates": candidates}


def _apply_cover_record(
    db_path: Path | str | None,
    game_id: int,
    *,
    local_cover_url: str,
    source: str,
    external_id: str | None,
    covers_dir: Path | str | None = None,
) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT id, cover_url FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise LookupError("Game not found.")
        old_cover_url = row["cover_url"]

        conn.execute(
            """
            UPDATE games
            SET cover_url = ?,
                external_source = ?,
                external_id = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (local_cover_url, source, clean_str(external_id), game_id),
        )
        if old_cover_url and old_cover_url != local_cover_url:
            delete_unused_cover_file(conn, old_cover_url, exclude_game_id=game_id, covers_dir=covers_dir)

        updated = fetch_game_dict(conn, game_id)
        assert updated is not None
        return updated


def fetch_and_apply_cover_for_game(
    db_path: Path | str | None,
    game_id: int,
    *,
    image_url: str | None = None,
    external_source: str | None = None,
    external_id: str | None = None,
    covers_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Fetch (or apply an explicit) cover image for a game and cache it locally."""
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT id, title, platform, link FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise LookupError("Game not found.")
        title = row["title"]
        platform = row["platform"]
        link = row["link"]

    # Explicit image URL apply (raises ValueError on invalid URL/image)
    if clean_str(image_url):
        local_url = download_and_cache_cover(image_url or "", covers_dir=covers_dir)
        source = clean_str(external_source) or "url"
        updated = _apply_cover_record(
            db_path,
            game_id,
            local_cover_url=local_url,
            source=source,
            external_id=external_id,
            covers_dir=covers_dir,
        )
        return {"matched": True, "source": source, "game": updated}

    # Hybrid cascade: IGDB -> Wikipedia -> Open Graph
    attempts: list[dict[str, Any]] = []
    if igdb_client.is_configured():
        try:
            attempts.extend(igdb_client.search(title, platform=platform, limit=3))
        except Exception:
            pass

    attempts.extend(search_wikipedia_cover(title, link=link, limit=2))

    og_cand = extract_opengraph_image(link)
    if og_cand is not None:
        attempts.append(og_cand)

    for cand in attempts:
        cand_url = cand.get("image_url")
        if not cand_url:
            continue
        try:
            local_url = download_and_cache_cover(cand_url, covers_dir=covers_dir)
        except Exception:
            continue
        source = str(cand.get("external_source") or "url")
        ext_id = cand.get("external_id")
        updated = _apply_cover_record(
            db_path,
            game_id,
            local_cover_url=local_url,
            source=source,
            external_id=ext_id,
            covers_dir=covers_dir,
        )
        return {"matched": True, "source": source, "game": updated}

    with get_conn(db_path) as conn:
        game = fetch_game_dict(conn, game_id)
        assert game is not None
    return {"matched": False, "source": None, "game": game}


# --- Background Backfill Manager ---


class CoverBackfillManager:
    """Single-worker background backfill manager with live progress and cancellation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status: dict[str, Any] = {
            "running": False,
            "total": 0,
            "processed": 0,
            "igdb": 0,
            "fallback": 0,
            "missing": 0,
            "errors": 0,
            "cancelled": False,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {**self._status, "igdb_configured": igdb_client.is_configured()}

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if self._status["running"]:
                self._cancel_event.set()
            return {**self._status, "igdb_configured": igdb_client.is_configured()}

    def _select_target_ids(
        self,
        db_path: Path | str | None,
        *,
        game_ids: list[int] | None,
        collection: str | None,
        status: str | None,
        overwrite: bool,
    ) -> list[int]:
        clauses: list[str] = []
        params: list[object] = []

        if game_ids:
            placeholders = ",".join("?" for _ in game_ids)
            clauses.append(f"g.id IN ({placeholders})")
            params.extend(int(gid) for gid in game_ids)

        if not overwrite and not game_ids:
            clauses.append("(g.cover_url IS NULL OR trim(g.cover_url) = '')")

        if collection:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM game_collections gc
                    JOIN collections c ON c.id = gc.collection_id
                    WHERE gc.game_id = g.id AND (c.slug = ? OR lower(c.name) = lower(?))
                )
                """
            )
            params.extend([collection, collection])

        if status:
            if status == "unassigned":
                clauses.append("g.status IS NULL")
            else:
                clauses.append("g.status = ?")
                params.append(status)

        sql = "SELECT g.id FROM games g"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY g.id ASC"

        with get_conn(db_path) as conn:
            return [int(r[0]) for r in conn.execute(sql, params).fetchall()]

    def start(
        self,
        db_path: Path | str | None,
        *,
        game_ids: list[int] | None = None,
        collection: str | None = None,
        status: str | None = None,
        overwrite: bool = False,
        covers_dir: Path | str | None = None,
        min_delay: float = 0.3,
    ) -> dict[str, Any]:
        with self._lock:
            if self._status["running"]:
                return {**self._status, "igdb_configured": igdb_client.is_configured()}

        targets = self._select_target_ids(
            db_path,
            game_ids=game_ids,
            collection=clean_str(collection),
            status=clean_str(status),
            overwrite=overwrite,
        )

        with self._lock:
            if self._status["running"]:
                return {**self._status, "igdb_configured": igdb_client.is_configured()}

            self._cancel_event.clear()
            self._status = {
                "running": bool(targets),
                "total": len(targets),
                "processed": 0,
                "igdb": 0,
                "fallback": 0,
                "missing": 0,
                "errors": 0,
                "cancelled": False,
            }
            if not targets:
                return {**self._status, "igdb_configured": igdb_client.is_configured()}

            worker = threading.Thread(
                target=self._run_worker,
                args=(db_path, targets, covers_dir, min_delay),
                daemon=True,
                name="cover-backfill-worker",
            )
            self._thread = worker
            worker.start()
            return {**self._status, "igdb_configured": igdb_client.is_configured()}

    def _run_worker(
        self,
        db_path: Path | str | None,
        targets: list[int],
        covers_dir: Path | str | None,
        min_delay: float,
    ) -> None:
        try:
            for idx, gid in enumerate(targets):
                if self._cancel_event.is_set():
                    with self._lock:
                        self._status["cancelled"] = True
                    break

                try:
                    result = fetch_and_apply_cover_for_game(db_path, gid, covers_dir=covers_dir)
                    with self._lock:
                        self._status["processed"] += 1
                        if result.get("matched"):
                            if result.get("source") == "igdb":
                                self._status["igdb"] += 1
                            else:
                                self._status["fallback"] += 1
                        else:
                            self._status["missing"] += 1
                except LookupError:
                    with self._lock:
                        self._status["processed"] += 1
                except Exception:
                    with self._lock:
                        self._status["processed"] += 1
                        self._status["errors"] += 1

                if min_delay > 0 and idx < len(targets) - 1 and not self._cancel_event.is_set():
                    self._cancel_event.wait(min_delay)
        finally:
            with self._lock:
                self._status["running"] = False

    def enqueue_background_fetch(
        self,
        db_path: Path | str | None,
        game_ids: list[int],
        *,
        covers_dir: Path | str | None = None,
    ) -> None:
        """Fire-and-forget cover fetch for newly created/imported games (unless disabled)."""
        if os.environ.get("GAME_TRACKER_AUTO_FETCH_COVERS", "1") == "0":
            return
        if not game_ids:
            return
        with self._lock:
            if self._status["running"]:
                return

        ids_copy = list(game_ids)

        def _bg() -> None:
            for idx, gid in enumerate(ids_copy):
                try:
                    with get_conn(db_path) as conn:
                        row = conn.execute("SELECT cover_url FROM games WHERE id = ?", (gid,)).fetchone()
                        if row is None or clean_str(row["cover_url"]):
                            continue
                    fetch_and_apply_cover_for_game(db_path, gid, covers_dir=covers_dir)
                except Exception:
                    continue
                if idx < len(ids_copy) - 1:
                    time.sleep(0.3)

        threading.Thread(target=_bg, daemon=True, name="cover-autofetch").start()


backfill_manager = CoverBackfillManager()
