# Simple Game Tracker — Configurable IGDB Release Scans Design

**Date:** 2026-12-29
**Status:** Approved
**Ships:** Before the initial public GitHub release, alongside `2026-12-29-simple-game-tracker-github-release-design.md`, as part of `SCHEMA_VERSION = 4`.
**Depends on:** Companion release spec §5.1–§5.5 (`.env` config, `ignored_games` lightweight blocklist, multi-platform `PLATFORM_TO_IGDB_IDS` / `map_igdb_platforms`, custom-platform merging in `/api/stats`, shared IGDB throttle + 429 retry, `IGDBClient.query_endpoint(endpoint, ...)` / `_post`, and `game_type` migration).

---

## 1. Intent & Why

Provide an **optional, built-in upcoming-release scan** powered by the app's existing IGDB integration so users don't need brittle external web scrapers or manual release spreadsheets to discover upcoming games.

Each user designs their own scans by choosing filters (platforms, release window, game types, genres, themes, modes, regions, hype, title words). Matching games land in Inbox (or wherever the scan targets) through the existing deduplicating import path. The app imposes **no curation of its own**: every restriction is a user-chosen filter.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Saved, named scans** stored in SQLite, each with its own filters, target status, optional target collection, and schedule. Any number of scans.
2. **Filter builder UI** in a native `<dialog>`, with option lists loaded live from IGDB (no hardcoded genre/theme/type/platform lists).
3. **Preview (dry run)** for saved *and unsaved* filter sets: shows what would be added, what is already in the library (with its current status), what was previously skipped/ignored (`ignored_games`), and counts per filter stage. Writes nothing.
4. **Run now** from the UI, a **CLI** (`python -m app.scan`) usable from cron / launchd / Task Scheduler / Docker, and an **optional per-scan schedule** honored by an in-process checker (on startup and hourly while the server runs).
5. **Run history** per scan (counts, inserted titles, errors).
6. **JSON export** of a scan result in the existing weekly-scan contract (`schema_version: "1.0"`, `batch_name`, `source_batch`, `target_status`, `target_collection`, `generated_at`, `sources`, `games[]`) so results can be saved or imported elsewhere via `POST /api/import`.
7. Inserted games get covers **without extra IGDB API calls** (cover `image_id` is fetched in the scan query; images come from the `images.igdb.com` CDN) when the scan's "fetch covers" option is on.

### Non-Goals
- **No release-date updates on existing games.** A scan never changes any field of an existing row (no TBD/year → exact-date upgrades).
- No scraping of retailer or editorial sites; IGDB is the only source.
- No built-in or seeded scans, presets, or default exclusions (no hidden "skip DLC" or "minimum hype" rules).
- No new columns on `games` (minimal-table invariant); no `Price`, `Rating`, `Co-op`, `Physical`.
- No notifications (email/push) when scans find games.
- No support for sources other than IGDB in this iteration (the `external_source` column leaves room later).

### Anti-Goals (failure even if it technically works)
- A scan that overwrites, re-statuses, or moves an existing game back to Inbox, or re-adds a previously skipped title from `ignored_games`.
- Exceeding IGDB rate limits or getting the user's Twitch credentials throttled/banned.
- The app breaking, slowing startup, or showing errors when IGDB keys are absent; the feature must be invisible-but-discoverable and fully optional.
- Any personal data (personal scans, platform defaults, or timezone) in tracked files.

---

## 3. Constraints

- Python 3.11+, FastAPI, stdlib `sqlite3` (WAL + `foreign_keys = ON`), stdlib `urllib.request` via the existing `http_request`; zero new runtime dependencies; zero-build vanilla HTML/CSS/ES modules.
- All inserts go through `app.importer.import_games` so `UNIQUE(normalized_title, edition_key)` and `(external_source, external_id)` dedupe across **both** `games` and `ignored_games` (plus the never-overwrite rule) hold automatically.
- All IGDB API traffic goes through `IGDBClient.query_endpoint` / `_post` and its process-wide ≤ 3 req/s limiter + 429 retry (companion release spec §5.5).
- XSS: every IGDB-sourced string (titles, genres, platform names, summaries) rendered via `textContent` / DOM builders; links validated `http(s)://`.
- Dialog patterns per `AGENTS.md` §4 (`<dialog closedby="any" aria-labelledby>`, `showModal()`, light-dismiss fallback, no `role="dialog"`).
- Sidebar structure invariant unchanged (Library / Collections / Archive).
- Tests isolated via `GAME_TRACKER_DB`, `GAME_TRACKER_COVERS_DIR`, `GAME_TRACKER_SKIP_DOTENV=1`, and a new `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1`; no test hits the real IGDB API.

---

## 4. Approaches Considered

1. **Saved scans in SQLite + in-app filter builder + CLI + optional schedule (Chosen).** Matches "let the end user design what they want to see," supports multiple scans, and works for people who don't keep the server running (startup catch-up, CLI for OS schedulers). Cost: v4 migration (additive tables only; no table rebuild).
2. *Config file (`data/scans.json`) + CLI only:* no migration, but users hand-edit JSON and look up IGDB IDs. Rejected: not end-user designable.
3. *Single scan in `.env`:* one scan, flat filters. Rejected: too limited for "anyone's needs."

Decided with the author: Approach 1, shipped **before** the initial public GitHub release as part of `SCHEMA_VERSION = 4` (together with the `ignored_games` blocklist in the companion release spec).

---

## 5. Detailed Design

### 5.1 Schema v4 (`app/db.py`)

Added in `SCHEMA_VERSION = 4` alongside `ignored_games` and the v4 `games` table rebuild in `2026-12-29-simple-game-tracker-github-release-design.md` §5.3. Fresh installs get all v4 tables directly from `SCHEMA_SQL`; existing v1–v3 DBs get `CREATE TABLE IF NOT EXISTS` for `scans` and `scan_runs` during `init_db()`.

```sql
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,           -- lower(trim(name)), same idea as normalized_title
    enabled INTEGER NOT NULL DEFAULT 1,
    filters TEXT NOT NULL DEFAULT '{}',      -- JSON, see 5.2
    target_status TEXT DEFAULT 'inbox'
        CHECK (target_status IN ('inbox','playing','to_play','played') OR target_status IS NULL),
    target_collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
    tag_existing_with_collection INTEGER NOT NULL DEFAULT 0,
    fetch_covers INTEGER NOT NULL DEFAULT 1,
    schedule_days INTEGER CHECK (schedule_days IS NULL OR schedule_days >= 1),  -- NULL = manual only
    last_run_at TEXT,                        -- ISO 8601 with local offset, last non-dry run
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    trigger TEXT NOT NULL CHECK (trigger IN ('manual','cli','schedule')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running','ok','error')),
    fetched_count INTEGER NOT NULL DEFAULT 0,  -- rows returned by IGDB
    matched_count INTEGER NOT NULL DEFAULT 0,  -- rows passing local filters
    inserted INTEGER NOT NULL DEFAULT 0,
    skipped_duplicates INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    inserted_titles TEXT NOT NULL DEFAULT '[]',  -- JSON array
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_scan_runs_scan ON scan_runs(scan_id, started_at DESC);
```

- Dry runs (preview) are **not** recorded in `scan_runs`.
- Deleting a scan deletes its runs; games are untouched.
- Deleting a collection sets `target_collection_id = NULL`; the scan keeps working with status only, and the UI shows "Target collection was deleted."
- Keep the last 50 runs per scan (trim on insert).

### 5.2 Filter model (`scans.filters` JSON, versioned)

```json
{
  "v": 1,
  "platform_ids": [130, 508],
  "window": { "past_days": 0, "future_days": 90 },
  "newly_added_days": 7,
  "release_region_ids": [],
  "game_type_ids": [],
  "genre_ids_any": [], "genre_ids_none": [],
  "theme_ids_any": [], "theme_ids_none": [],
  "game_mode_ids_any": [],
  "min_hypes": 0,
  "title_exclude": []
}
```

| Field | Meaning | Empty / default |
| :--- | :--- | :--- |
| `platform_ids` | IGDB platform IDs; a game qualifies only via a release on one of these. **Required, ≥ 1.** | — (validation error) |
| `window` | Qualifying release date ∈ [run date − `past_days`, run date + `future_days`], local calendar days. | `0` / `90` |
| `newly_added_days` | If set, **also** include games on the chosen platforms that were added to IGDB within the last N days, even with no date or a date outside the window (captures fresh announcements). `null` = off. | `null` |
| `release_region_ids` | Only releases in these IGDB regions qualify (and drive the chosen date). | any region |
| `game_type_ids` | Allowed IGDB `game_type`s (main game, DLC, remaster, port, …). | all types |
| `genre_ids_any` / `_none` | Must have ≥ 1 of / none of. | no constraint |
| `theme_ids_any` / `_none` | Same for themes. | no constraint |
| `game_mode_ids_any` | Must have ≥ 1 of (single-player, co-op, …). | no constraint |
| `min_hypes` | Minimum IGDB `hypes`. | `0` (no constraint) |
| `title_exclude` | Case-insensitive substrings; any match excludes. | none |

- The only defaults are "you must pick platforms" and a 90-day window. No other restriction exists in code (author's explicit requirement). There is no result cap; the Preview shows counts so users can tighten filters themselves.
- Unknown keys are ignored; missing keys take defaults. Validated with a Pydantic model (`ScanFilters`) in `app/models.py`.
- IDs (not names) are stored so IGDB renames don't break scans; the UI shows names from the live option lists and shows "Unknown (#id)" for IDs IGDB no longer returns.

### 5.3 IGDB query & local matching (`app/scan.py`)

- **Single source of truth:** `matches(game: dict, filters: ScanFilters, today: date) -> MatchResult` in Python decides inclusion and returns the **qualifying release** (platform ID, date, date format, region). Every filter is evaluated here.
- **Server-side narrowing (performance only):** build an Apicalypse query on `/games` that pushes down the safe *inclusive* conditions: `release_dates.platform = (ids)`, the window on `release_dates.date` (OR `created_at >= now − newly_added_days`), `game_type = (ids)` if set, `hypes >= n` if > 0. Because IGDB evaluates conditions on multi-valued sub-objects independently (a game's platform and date conditions can match *different* `release_dates` entries), the local `matches()` must re-verify that **one** release satisfies platform + window + region together. Exclusion filters (`_none`, `title_exclude`) are applied locally only.
- **Fields requested:** `name, slug, url, game_type, hypes, created_at, first_release_date, summary, genres.name, themes.name, game_modes, platforms.name, release_dates.platform, release_dates.date, release_dates.date_format, release_dates.release_region, release_dates.human, websites.url, cover.image_id`. The builder must verify current field names against live IGDB docs (`date_format` / `release_region` replaced the older `category` / `region` on `release_dates`) and fall back to the old names if a response carries them.
- **Pagination:** `sort id asc; limit 500; offset k` until a page returns < 500 rows. All calls via `IGDBClient._post` (throttled).
- **Option lists:** `GET /api/scan-options` returns `{platforms, game_types, genres, themes, game_modes, release_regions}` as `[{id, name}]` from IGDB endpoints `platforms`, `game_types`, `genres`, `themes`, `game_modes`, `release_date_regions`; cached in memory for 24h per process. Platforms include an `abbreviation` and a `known` flag (true when the ID appears in `PLATFORM_TO_IGDB_IDS`) so the UI can list the tracker's known platforms first.

### 5.4 Mapping an IGDB game to an import row

| Import field | Source |
| :--- | :--- |
| `title` | `name` (trimmed) |
| `platform` | From the qualifying release's platform ID: reuse release `map_igdb_platforms(ids, preferred_platform)` across all of the game's qualifying platform IDs (so Switch + Switch 2 collapses to `"Switch / Switch 2"`). If the ID isn't in `PLATFORM_TO_IGDB_IDS`, use IGDB's platform name verbatim (shows up as a custom platform in `/api/stats`). |
| `release_date` | Qualifying release by `date_format`: exact day → `YYYY-MM-DD`; month-only → `YYYY` with `"release window: <Month YYYY>"` in notes (the timestamp's day is a placeholder, so it is not stored); year → `YYYY`; quarter → `YYYY` + `"release window: Qn YYYY"` in notes; TBD → `"TBD"`; no qualifying dated release (newly-added path) → `null`. |
| `genre_tags` | Existing `extract_igdb_genre_tags` |
| `link` | Existing `select_igdb_link` (Wikipedia → official store/platform → official site → IGDB `url`) |
| `notes` | `trim_summary(summary, 200)` plus any release-window caveat, joined with `" | "` |
| `source_batch` | `"Scan: <scan name> – <Month D, YYYY>"` (local date) |
| `edition_key` | `""` |
| `external_source` / `external_id` | `"igdb"` / `str(id)` (existing columns) |
| `cover_url` | not set at import; see 5.6 |

**Importer extension (`app/importer.py`):** `import_games` already stores `external_source` / `external_id` on insert; extend its pre-insert duplicate check (per companion release spec §5.3) to check **both** `games` and `ignored_games` by `(normalized_title, edition_key)` AND (when non-empty) `(external_source, external_id)`. That catches IGDB title renames (such as a subtitle being added) and guarantees previously skipped titles in `ignored_games` are never re-inserted or tagged with collections.

### 5.5 Run modes (`app/scan.py`)

- `preview_scan(filters, *, target_status, target_collection) -> PreviewResult`: fetch + match + map, then classify each mapped row against `games` and `ignored_games` **without writing**:
  - `new`: in neither `games` nor `ignored_games`
  - `duplicate`: already in `games` (with existing game `id`, `title`, and `status` / `'collection_only'`), OR already in `ignored_games` (with `ignored_id`, `title`, `status: "skipped"`, and `date_skipped` so the UI clearly badges `"Already skipped"`)
  - `invalid`: missing title or invalid target (with reason)
  Also returns `fetched_count`, `matched_count`, and per-filter drop counts.
- `run_scan(scan_id, *, trigger) -> RunResult`: per-scan lock (no concurrent runs of the same scan; a second request returns `409`). Inserts a `scan_runs` row with `status='running'`, runs `import_games` with the scan's target status/collection, then marks the run `ok`/`error` and updates `scans.last_run_at` (only on `ok`). Then queues covers (5.6).
- Both are synchronous (FastAPI `def` endpoints run in the threadpool). A typical scan is a handful of throttled requests; the UI shows a busy state.
- **No IGDB keys:** preview/run return `409` with `"IGDB credentials not configured"`; scheduled checks skip silently (no run rows).
- **IGDB errors mid-run:** abort, record `status='error'` with message; nothing partial is imported (import only happens after all pages are fetched and mapped).

### 5.6 Covers for inserted games

If `fetch_covers` is on, for each newly inserted game whose IGDB row had `cover.image_id`, download `https://images.igdb.com/igdb/image/upload/t_cover_big/<image_id>.jpg` through the existing `download_and_cache_cover` / `_apply_cover_record` path in a background thread (reuse `CoverBackfillManager` patterns). CDN image downloads aren't IGDB API calls, but keep the backfill's small inter-download delay. Games without an `image_id` are left for the normal cover backfill.

### 5.7 Scheduling

- `scans.schedule_days` (`NULL` = manual only; UI offers Manual / Daily / Weekly / Every N days).
- **Due rule:** `enabled AND schedule_days IS NOT NULL AND (last_run_at IS NULL OR now − last_run_at ≥ schedule_days days)`. Comparisons are on absolute time (ISO with offset), so timezone changes and DST are harmless. Run dates for windows and batch names use the system's local timezone (no hardcoded zone).
- **In-process checker:** started from `lifespan` in a daemon thread. It runs due scans ~30 s after startup, then rechecks hourly; it runs scans sequentially, with `trigger='schedule'`. Disabled entirely when `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` (set in tests). It stops cleanly on shutdown.
- **Multiple processes** (e.g. server + a CLI cron job at the same moment): guard with a DB-level claim. Atomically `UPDATE scans SET last_run_at = <now> WHERE id = ? AND (<due condition>)` before running; only the claimer runs. On error, restore the previous `last_run_at` so it retries next check.

### 5.8 CLI (`python -m app.scan`)

```
python -m app.scan --list                         # scans with schedule, last run, due?
python -m app.scan --scan "Switch upcoming"      # run one (trigger='cli')
python -m app.scan --due                          # run all due scans (for cron/launchd/Task Scheduler)
python -m app.scan --scan NAME --dry-run          # print preview summary, write nothing
python -m app.scan --scan NAME --dry-run --export out.json   # write weekly-scan-contract JSON
python -m app.scan ... --db path/to.db            # override DB (else GAME_TRACKER_DB / default resolution)
```

Exit codes: `0` ok, `1` any scan errored, `2` usage/config error (unknown scan, missing IGDB keys). Loads `.env` via `app.config` like the server. `README.md` documents a cron line, a launchd plist example, and a Windows Task Scheduler example in prose (no plist committed).

**Export contract:** `schema_version: "1.0"`, `batch_name` = `source_batch` = `"Scan: <name> – <Month D, YYYY>"`, `target_status` / `target_collection` (slug or `null`) from the scan, `generated_at` ISO 8601 with local offset, `sources: ["IGDB (https://www.igdb.com)"]`, `games[]` with `title, platform, release_date, genre_tags, source_batch, notes, link, edition_key` (plus `external_source`/`external_id`, which the importer now accepts). Must round-trip through `POST /api/import`.

### 5.9 API (`app/main.py`)

| Method & path | Purpose |
| :--- | :--- |
| `GET /api/scan-options` | IGDB option lists (5.3); `409` if no keys |
| `GET /api/scans` | List scans with `last_run`, `next_due_at`, `target_collection` (slug + name or null) |
| `POST /api/scans` | Create (`name`, `filters`, `target_status`, `target_collection` slug/name, `tag_existing_with_collection`, `fetch_covers`, `schedule_days`, `enabled`); `409` on duplicate name |
| `PATCH /api/scans/{id}` | Partial update (`model_dump(exclude_unset=True)`) |
| `DELETE /api/scans/{id}` | Delete scan + runs |
| `POST /api/scans/preview` | Preview an **unsaved** body (filters + targets) |
| `POST /api/scans/{id}/preview` | Preview a saved scan |
| `POST /api/scans/{id}/run` | Run now (`trigger='manual'`); `409` if already running or no keys |
| `GET /api/scans/{id}/runs?limit=20` | Run history |
| `GET /api/scans/{id}/export` | Dry-run result as weekly-scan-contract JSON download |

`/api/stats` gains `scans_enabled: bool` (IGDB configured) so the UI can show setup guidance.

### 5.10 UI (`static/index.html`, `static/app.js`, `static/styles.css`)

- **Entry point:** a "Scans" button next to the existing Import/Export controls (not a sidebar section; the sidebar invariant is unchanged). After a run inserts games, the Inbox count updates and a toast says "Scan '<name>': N added, M already in library."
- **Scans dialog (`#scans-dialog`):** list of scans (name, schedule, last run summary, enabled toggle, Run / Preview / Edit / Delete). Empty state: "No scans yet. Create one to pull upcoming games from IGDB into your Inbox." When IGDB isn't configured: setup instructions pointing to `.env.example` / README, and no option loading.
- **Scan editor (same dialog, second view):**
  - Name; Enabled.
  - Platforms: searchable checkbox list; tracker-known platforms first, then "All IGDB platforms" (collapsible).
  - Release window: "from [past_days] days ago to [future_days] days ahead"; "Also include games newly added to IGDB in the last [N] days" (checkbox + number).
  - Regions, game types, game modes: checkbox groups.
  - Genres and themes: each option is a tri-state chip (any / include / exclude) mapping to `_any` / `_none`.
  - Minimum hype (number); title words to exclude (textarea, one per line).
  - Destination: target status select (Inbox default, To Play, Currently Playing, Played, None/collection-only); target collection select (optional); "Also tag existing games with this collection"; "Fetch covers for new games".
  - Schedule: Manual / Daily / Weekly / Every N days.
  - **Preview** button (works before saving) → results table inside the dialog: three groups (Would add / Already in library, with status badges / Invalid), plus per-filter drop counts ("142 from IGDB → 37 after genre filters → 31 after title words"). **Save** and **Save & Run**.
- Runs history: expandable per scan (last 20 runs, inserted titles list).
- All IGDB strings rendered via `textContent`; external links validated.

### 5.11 Testing (`tests/test_scan.py`, plus additions to `tests/test_api.py`)

A fake IGDB client (monkeypatched `IGDBClient._post` / injected) returns canned rows per endpoint; no network.
- Migration: synthetic v3 DB → v4 adds `ignored_games`, `scans`, and `scan_runs`, migrates skipped rows out of `games`, preserves active games and collections, sets `user_version = 4`, and passes `foreign_key_check`.
- `matches()`: multi-valued release semantics (platform matches one release, date matches another → excluded); region filter picks the region's date; each `_any` / `_none` filter; `min_hypes`; `title_exclude`; `newly_added_days` with null dates.
- Mapping: each `date_format` → `release_date` + notes; Switch/Switch 2 collapse; unknown platform ID → IGDB name; `external_id` stored.
- Dedupe: title in `ignored_games` stays ignored (never inserted into `games` or tagged with collections) and is reported in preview/import duplicates as `"skipped"`; `external_id` match in `games` or `ignored_games` with a different title is treated as a duplicate; re-running a scan inserts 0.
- Preview writes nothing (row counts unchanged, no `scan_runs`).
- Run: `scan_runs` recorded, `last_run_at` updated on ok and not on error; IGDB error mid-pagination imports nothing; concurrent run → `409`.
- Scheduler due logic with an injected clock; DB claim prevents double runs; `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` disables the checker.
- No keys: endpoints `409`, `scans_enabled = false`, startup unaffected.
- CLI: `--list`, `--due`, `--dry-run --export` produce contract JSON that `POST /api/import` accepts; exit codes.
- Collection deletion sets `target_collection_id` NULL; scan still runs.
- Backup round-trip: `GET /api/export` includes saved `scans` (with `target_collection` slug) and `POST /api/import` restores them idempotently on an empty DB (see companion release spec §5.3).

---

## 6. Left to the Builder

- Exact Apicalypse query composition and how much to push server-side, as long as `matches()` remains authoritative.
- Option-list cache mechanics (in-memory 24h is the requirement; persistence optional).
- Dialog layout, CSS, and chip styling within existing design tokens.
- Module split (`app/scan.py` may split into `scan_filters.py` / `scan_runner.py` if it grows).
- Toast implementation (reuse existing status/notice patterns if present).
- Run-history trimming strategy (50 per scan is the requirement).
