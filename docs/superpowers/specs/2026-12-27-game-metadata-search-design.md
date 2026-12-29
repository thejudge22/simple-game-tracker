# Game Metadata Search on Add/Edit — Design

**Date:** 2026-12-27  
**Status:** Approved

## 1. Intent & Why
Eliminate manual data entry when adding a game by searching our existing metadata sources (IGDB and Wikipedia) from the top of the Add/Edit Game modal and auto-filling the game's details and cover art in one click.

## 2. Goals, Non-Goals & Anti-Goals
- **Goals:**
  - Top-of-modal metadata search in **Add Game** that populates **Title**, **Platform**, **Release Date**, **Genre / Tags**, **Notes** (trimmed summary), **Link**, and **Cover Art** (cached locally on Save), plus `external_source` / `external_id`.
  - Collapsible **Fill Missing Details** lookup in **Edit Game** that fills **only blank fields** so curated values aren't overwritten.
  - Inline **"In library"** indicator on results already present in SQLite (including `Skipped` and collection-only rows).
- **Non-Goals:**
  - No SQLite schema changes (`SCHEMA_VERSION` stays `2`), no new Python/JS runtime dependencies, and no changes to `seed_data.json`, `HANDOFF.md`, or the existing Cover Art picker/backfill workflow.
- **Anti-Goals:**
  - Never clobber `Status`, `Played`/dates, `Source Batch`, or `Collections`.
  - Never mutate the database or cache cover files on lookup click before Save.
  - Never render untrusted external metadata via unsanitized `innerHTML`.

## 3. Approaches Considered & Chosen
1. **Dedicated single-call `GET /api/metadata/search` (Chosen):** Queries IGDB for full metadata in one request (without excluding games that lack covers), falls back to Wikipedia's summary API, and checks local SQLite for duplicates. Fast and clean.
2. **Two-step search + Wikipedia infobox wikitext parsing:** Rejected — adds a second round-trip pause and brittle wikitext regexes.
3. **Extend `/api/covers/search` in place:** Rejected — conflates cover-required image deduplication with title/metadata search.

## 4. Architecture & Decisions
- **Backend (`app/covers.py`, `app/metadata.py`, `app/main.py`):**
  - Expose `IGDBClient.query_games(body_str)` in `app/covers.py` so `app/metadata.py` reuses Twitch OAuth token caching and `covers.http_request` without duplicating auth logic.
  - New `app/metadata.py` module importing `from app import covers` (module import) for clean test monkeypatching.
  - New route `GET /api/metadata/search?q=&platform=&limit=8`:
    - **IGDB query:** Fetches `id,name,first_release_date,release_dates.date,release_dates.platform,release_dates.human,platforms.id,platforms.name,genres.name,summary,url,websites.url,cover.image_id,category` with no `where cover != null` filter.
    - **Platform mapping:** Maps to `CANONICAL_PLATFORMS` (`Switch / Switch 2` when both 130 & 508 exist; prefers current form platform if matched; else newest Nintendo platform; else `"Other"`).
    - **Release date:** Earliest timestamp matching the mapped Nintendo platform from `release_dates` as `YYYY-MM-DD`, else `first_release_date`, else `"TBD"` if listed, else `null`.
    - **Genre tags:** Deduplicated IGDB `genres.name` (up to 3) joined with `" / "`.
    - **Notes:** First 1–2 sentences of IGDB `summary` (or Wikipedia `extract`/`description`), trimmed cleanly to ~260 chars.
    - **Link:** Prefers `en.wikipedia.org`, then `nintendo.com`, then first non-social official website from `websites.url`, falling back to IGDB `url` (or Wikipedia page URL).
    - **Local duplicate check:** Batch queries `games` by `normalized_title` and attaches `existing_game: {id, title, status}` when already tracked.
    - **Wikipedia fallback:** Runs when IGDB isn't configured or returns fewer than 3 matches (and degrades gracefully if IGDB errors). Deduplicates Wikipedia results matching an IGDB normalized title.
- **Frontend (`static/index.html`, `static/styles.css`, `static/app.js`):**
  - Top-of-modal `.metadata-lookup` section in `#game-dialog`.
  - Pressing `Enter` in the lookup input runs search instead of submitting the modal.
  - **Add mode:** open by default, autofocuses lookup input; clicking a result fills Title, Platform, Release Date, Genre / Tags, Notes, Link, and stages the cover (cached locally via `/api/games/{id}/cover/fetch` after `POST /api/games`).
  - **Edit mode:** collapsed behind `Lookup Missing Details`; clicking a result fills only blank fields and stages the cover only if blank, saving everything on `Save Changes`.
  - Closing the dialog clears pending cover/metadata staging so Cancel leaves everything untouched.

## 5. Calls Made
- Trims imported summaries to ~260 chars (1–2 sentences) so the Notes column stays scannable.
- Keeps `app/metadata.py` as a dedicated module reusing `app/covers.py` helpers.
- Stages cover caching in both Add and Edit modes until Save so Cancel has zero side effects.
