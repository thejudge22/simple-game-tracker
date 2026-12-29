# Game Cover Thumbnails & Grid View — Design

**Date:** 2026-12-27  
**Status:** Approved

## 1. Intent & Why
Make it effortless to recognize any game at a glance while browsing lists and collections — matching the clean, dense portrait box-art look of Simone Montalto's *Game Tracker* — while keeping the fast, keyboard-friendly table workflow intact for triaging and editing.

## 2. Goals, Non-Goals & Anti-Goals
- **Goals:**
  - Compact portrait thumbnails alongside titles in **Table view** (no new table columns).
  - A **Table | Grid** toggle on every view, with a clean portrait `3:4` cover wall matching the *Game Tracker* reference screenshot.
  - Hybrid cover sourcing: **IGDB** primary (when `IGDB_CLIENT_ID` / `IGDB_CLIENT_SECRET` are configured), **Wikipedia / link `og:image`** keyless fallback, and a per-game **Cover Picker / Upload / URL** control to fix any mismatch in one click.
  - Local image caching in `data/covers/` so covers load instantaneously and work offline.
  - One-click **Fetch Covers** backfill for the 215 existing games, plus non-blocking background auto-fetch on future adds and imports.
- **Non-Goals:**
  - No SQLite schema migration, no extra metadata columns (`company`, ratings, etc.), no Node/npm build step, and no changes to `seed_data.json` or `HANDOFF.md`.
- **Anti-Goals:**
  - Cluttered cards covered in text/badges.
  - Slow or flaky page loads from third-party hotlinks or blocking add/import on external API calls.
  - Writing, echoing, or logging any API credentials inside the workspace.

## 3. Approaches Considered & Chosen
1. **IGDB-only:** Cleanest `3:4` art, but fails when keys aren't configured or for unreleased titles not yet on IGDB.
2. **Keyless-only (Wikipedia / page metadata):** Zero setup, but inconsistent aspect ratios and gaps for upcoming Switch 2 titles.
3. **Hybrid — IGDB primary + keyless fallback + manual picker/upload + local cache (Chosen):** Best visual quality from IGDB when `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` are configured, graceful fallback when IGDB misses or is unavailable, and instant manual override per game.

## 4. Architecture & Decisions
- **Schema reuse (zero migrations):** Uses existing v2 columns `games.cover_url`, `games.external_source`, `games.external_id`, and `collections.display_mode`.
- **Zero new dependencies:** Backend cover service (`app/covers.py`) uses Python stdlib (`urllib.request`, `html.parser`, `hashlib`, `threading`).
- **IGDB credentials (optional environment variables):**
  - `IGDB_CLIENT_ID`
  - `IGDB_CLIENT_SECRET`
  - Loaded from environment variables (or `.env`); fails open gracefully to keyless fallbacks if unavailable.
- **Local cover cache (`data/covers/`, gitignored):**
  - Overridable via `GAME_TRACKER_COVERS_DIR`.
  - Validates magic bytes (JPEG, PNG, WebP, GIF only; rejects SVG/HTML) and max size 5 MB.
  - Stores content-hashed `<sha256[:16]>.<ext>` atomically, served via `GET /covers/{filename}` with immutable cache headers.
  - Deletes unreferenced local files when replaced, cleared, or when a game is deleted.
- **API endpoints (`app/main.py`):**
  - `GET /covers/{filename}`
  - `GET /api/covers/search?q=&platform=&link=&limit=`
  - `POST /api/games/{id}/cover/fetch`
  - `POST /api/games/{id}/cover/upload`
  - `DELETE /api/games/{id}/cover`
  - `POST /api/covers/backfill`, `GET /api/covers/backfill/status`, `POST /api/covers/backfill/cancel`
- **Frontend UI:**
  - Segmented **Table | Grid** toggle per view (`collections.display_mode` in SQLite; built-in views in `localStorage`).
  - Table view: `30×40px` (`3:4`) thumbnail inside `th.col-title` next to the title.
  - Grid view: responsive `repeat(auto-fill, minmax(136px, 1fr))` portrait `3:4` cover wall, hover/focus title+platform overlay, subtle corner played badge only in mixed views (Collections / All Games), typographic fallback card when missing.
  - Edit/Add Game modal: promoted Cover Art section with preview, Auto-Fetch, Search Covers inline strip, Upload, Remove, and URL input.
  - Topbar **Fetch Covers** button + inline live progress banner with Stop control.

## 5. Calls Made
- Clicking a tile in **Grid view** opens the **Edit Game** modal (rather than a separate detail drawer).
- Collections keep their `'table'` default until toggled to **Grid**.
- Uses stdlib `urllib.request` with zero new runtime dependencies.
- Caches Retina-sharp `t_cover_big_2x` (528×748) locally in `data/covers/`.
