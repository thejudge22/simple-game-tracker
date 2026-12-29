# Game Metadata Search on Add/Edit — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a top-of-modal metadata search bar to the Add/Edit Game modal backed by a dedicated `GET /api/metadata/search` endpoint (IGDB primary + Wikipedia fallback + local in-library check) so picking a match populates Title, Platform, Release Date, Genre / Tags, Notes (trimmed summary), Link, and Cover Art (cached locally on Save).

**Architecture:** Extract a reusable `IGDBClient.query_games` helper in `app/covers.py`, implement field mapping, Wikipedia fallback, and duplicate checking in `app/metadata.py`, expose `GET /api/metadata/search` in `app/main.py`, and render a top-of-modal lookup panel in `static/index.html`, `static/styles.css`, and `static/app.js`.

**Tech Stack:** Python 3.11+, FastAPI, built-in `sqlite3`, stdlib `urllib.request`, vanilla HTML/CSS/ES modules, pytest.

**Spec:** `docs/superpowers/specs/2026-12-27-game-metadata-search-design.md`

## Global Constraints
- Zero new Python or JS runtime dependencies (stdlib `urllib.request`, vanilla HTML/CSS/ES modules).
- Zero SQLite schema migrations (`SCHEMA_VERSION` stays `2`).
- Never overwrite, reset, or run tests against `data/nintendo_games.db` (always use `GAME_TRACKER_DB` in `tmp_path`).
- Never alter `seed_data.json` or `HANDOFF.md`.
- XSS-safe frontend: render all external metadata strictly via `textContent` and DOM builders; validate URLs before rendering.

---

### Task 1: Expose `IGDBClient.query_games` in `app/covers.py`
- [ ] Add `query_games(self, body_str: str) -> list[dict[str, Any]]` on `IGDBClient`.
- [ ] Keep `_query_raw` delegating cleanly for backwards compatibility.

### Task 2: Create `app/metadata.py`
- [ ] Import `from app import covers` (module import for monkeypatch testability).
- [ ] Implement `map_igdb_platforms`, `extract_igdb_release_date`, `extract_igdb_genre_tags`, `trim_summary`, `select_igdb_link`.
- [ ] Implement `search_igdb_metadata`, `search_wikipedia_metadata`, and `search_game_metadata`.

### Task 3: Wire `GET /api/metadata/search` in `app/main.py`
- [ ] Register `@app.get("/api/metadata/search")` accepting `q`, `platform`, and `limit`.

### Task 4: Frontend Modal Lookup (`static/index.html`, `static/styles.css`, `static/app.js`)
- [ ] Add `.metadata-lookup` section to `#game-dialog` and remove `autofocus` from `#game-title`.
- [ ] Add light/dark token-matched CSS styles for lookup panel, candidate rows, thumbnails, source badges, and in-library pill.
- [ ] Add Add/Edit behavior, Enter-to-search, staging on Save, Edit fill-blanks-only, and cleanup on dialog close.

### Task 5: Tests & Verification
- [ ] Add metadata search unit/API tests (IGDB mapping, coverless + TBD, platform preference, `existing_game`, Wikipedia fallback, IGDB error resilience, title dedupe, static HTML elements).
- [ ] Run `node --check static/app.js`, `bash -n start "Start Game Tracker.command"`, and `uv run --offline --with httpx --with pytest python -m pytest -v`.
