# Simple Game Tracker — Public GitHub Release, Multi-Platform, Lightweight Ignore List & IGDB Scan Groundwork Design

**Date:** 2026-12-29  
**Status:** Approved  
**Companion Spec (also pre-release):** `docs/superpowers/specs/2026-12-29-igdb-release-scan-design.md`

---

## 1. Intent & Why

Convert the personal macOS **Nintendo Game Tracker** workspace into **Simple Game Tracker**—a feature-complete, clean, open-source, multi-platform game library tracker ready for its v1.0 public release on GitHub.

All planned v1.0 features ship **before** the public GitHub release so post-release work is strictly maintenance and bug fixes rather than schema/feature churn:
1. **Multi-platform & open-source packaging:** Rebrand to *Simple Game Tracker*, support PC/console/handheld/mobile platforms, load configuration from `.env` (with an optional gitignored `start.local.sh` hook for local secret managers), start fresh installs empty at `data/games.db` while falling back seamlessly to an existing `data/nintendo_games.db`, and add cross-platform launchers, Docker, MIT license, and GitHub Actions CI with zero personal data leaks.
2. **Lightweight `ignored_games` blocklist (`SCHEMA_VERSION = 4`):** Stop storing rejected Inbox games in `games`. Skipping a game deletes it from `games` (and deletes any unused cached cover file) and records only a tiny tombstone in `ignored_games` so future imports and scans never re-add it to Inbox—keeping `total_games`, `All Games`, cover backfill, and filter dropdowns strictly limited to games the user actually wants.
3. **Configurable IGDB Release Scans (`SCHEMA_VERSION = 4`):** Built-in, optional, user-filtered IGDB release scanning (detailed in companion spec `2026-12-29-igdb-release-scan-design.md`) backed by a shared process-wide IGDB rate limiter and HTTP 429 retry layer in `IGDBClient`.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Rebrand to "Simple Game Tracker":** Update app title, UI header branding, package name (`simple-game-tracker`), export backup filename prefix (`simple-game-tracker-backup-YYYY-MM-DD.json`), HTTP `User-Agent`, macOS `.command` launcher (`Start Simple Game Tracker.command`), and documentation.
2. **Multi-Platform Expansion:** Expand `CANONICAL_PLATFORMS`, IGDB platform ID mappings (`PLATFORM_TO_IGDB_IDS`), `PLATFORM_PRIORITY`, and official store host link prioritization across PC / Mac / Linux / Steam Deck, Nintendo, PlayStation, Xbox, Sega, and retro/mobile platforms. Merge any distinct custom `games.platform` values stored in SQLite into `/api/stats` `platforms` (before `"Other"`) so custom or IGDB-discovered platform names always appear in UI filters.
3. **Lightweight `ignored_games` Blocklist (Schema v4):**
   - Replace `games.status = 'skipped'` (and `games.date_skipped`) with a dedicated `ignored_games` table holding only `(id, title, normalized_title, edition_key, external_source, external_id, date_skipped, created_at)`.
   - Migrate existing v1/v2/v3 databases cleanly to `SCHEMA_VERSION = 4`: move uncollected `status = 'skipped'` rows out of `games` into `ignored_games` (and delete their unused cached cover files), convert any collection-linked `status = 'skipped'` rows to `status = NULL` (collection-only) so collection memberships are never lost, and rebuild `games` without `'skipped'` or `date_skipped`.
   - Deduplicate routine imports (`POST /api/import`, `POST /api/import/csv`) and IGDB scans against **both** `games` and `ignored_games` (by `(normalized_title, edition_key)` and non-empty `(external_source, external_id)`).
   - Render the muted **Skipped** Archive view in the sidebar from `ignored_games` as a compact title/date list with **Restore to Inbox**, **Restore to To Play**, and **Forget** actions.
4. **Scan-Ready IGDB Client & Configurable IGDB Release Scans:**
   - Generalize `IGDBClient` in `app/covers.py` to query arbitrary IGDB v4 endpoints (`_post(endpoint, body, token)`) behind a process-wide ≤ 3 req/s rate limiter with HTTP 429 exponential backoff retry (1s, 2s, 4s), and migrate deprecated IGDB `category` queries to `game_type`.
   - Ship the full Configurable IGDB Release Scans feature (`scans` + `scan_runs` tables in `SCHEMA_VERSION = 4`, Filter Builder `<dialog>`, Preview, Run Now, `python -m app.scan` CLI, and optional per-scan schedule) per companion spec `2026-12-29-igdb-release-scan-design.md`.
5. **Standardize Secrets & Configuration (`.env` + Optional Local Hook):**
   - Remove all hardcoded 1Password CLI, macOS Keychain lookup, and private vault logic from `./start`.
   - Load configuration from environment variables and an optional gitignored `.env` file via stdlib `app/config.py`, documented by committed `.env.example`.
   - Source an optional gitignored `./start.local.sh` hook from `./start` so local secret-manager integration stays outside tracked files.
6. **Eliminate Personal Data & Auto-Seeding on Fresh Installs:**
   - Start fresh installs with an **empty** SQLite database at `data/games.db` (no automatic seeding unless `GAME_TRACKER_SEED_ON_EMPTY` is set, e.g. via `./start --demo`).
   - Preserve backward compatibility with existing local installs: when `GAME_TRACKER_DB` is unset and `data/games.db` does not exist yet, fall back to `data/nintendo_games.db` if present on disk.
   - Move personal root artifacts (`seed_data.json` and `HANDOFF.md`) into gitignored `data/local-archive/`.
   - Tighten `.gitignore` to ignore all of `data/*` (except `!data/.gitkeep`), `.env`, `.env.*` (except `!.env.example`), and `start.local.sh`.
   - Provide `examples/sample_library.json` and `tests/fixtures/seed_fixture.json`, and scrub personal paths, names, Google Sheet/Doc links, and 1Password vault references from `AGENTS.md`, `docs/superpowers/` (kept tracked in Git once sanitized), and all other tracked files.
7. **Cross-Platform Startup & Open-Source Packaging:**
   - Make `./start` portable across macOS, Linux, and WSL (`--no-open`, `--dev`, `--demo`, `--help`), add `start.bat` for Windows, rename `Start Simple Game Tracker.command`, and add `MIT` `LICENSE`, `Dockerfile` + `compose.yaml`, `.github/workflows/ci.yml`, and rewritten `README.md` + `AGENTS.md`.

### Non-Goals
- No changes to the minimal `games` table column philosophy (do **not** add `Price`, `Rating`, `Co-op`, or `Physical` columns).
- No authentication/multi-user system (single-user local/self-hosted app; docs warn not to expose `HOST=0.0.0.0` publicly without a reverse-proxy auth layer).
- No in-app Settings modal for writing API secrets to disk via HTTP endpoints.
- No automatic updating of `release_date` (such as `TBD` → exact date) on existing `games` rows during imports or scans.

### Anti-Goals
- **Never** overwrite, delete, or run tests against the author's live `data/nintendo_games.db` or active library covers in `data/covers/*` during development or test runs (the v3 → v4 migration runs normally on real app startup and only removes cached covers belonging exclusively to uncollected `status = 'skipped'` rows being moved to `ignored_games`).
- **Never** leave any Google Sheet/Doc ID/URL, personal macOS home-directory path, or 1Password vault/item identifier anywhere in tracked files.
- **Never** introduce Node/npm build steps or heavy third-party Python dependencies.

---

## 3. Constraints

- **Stack:** Python 3.11+, FastAPI, stdlib `sqlite3` (`WAL` + `foreign_keys = ON`), stdlib `urllib.request`, zero-build vanilla HTML5 / CSS3 (`light-dark()` + `prefers-color-scheme` fallback) / ES modules.
- **Runtime dependencies:** Keep strictly to `fastapi`, `uvicorn[standard]`, and `python-multipart` (with explicit lower-bound versions); `pytest` and `httpx` remain dev/test-only dependencies.
- **Domain invariants (v4):**
  - `UNIQUE(normalized_title, edition_key)` case-insensitive deduplication in both `games` and `ignored_games`, plus additive `(external_source, external_id)` deduplication during routine imports and scans; a title+edition never exists in `games` and `ignored_games` simultaneously.
  - Valid `games.status` values: `'inbox'`, `'playing'`, `'to_play'`, `'played'`, or `NULL` (collection-only). `status` ↔ `played` synchronization preserved.
  - Many-to-many collections orthogonal to `status`.
  - Sidebar structure preserved: **Library** (`Inbox`, `Currently Playing`, `To Play`), **Collections** (dynamic list + `+`), **Archive** (`Played`, `Skipped`, `All Games` — all muted), plus top-level action buttons (`Import`, `Export`, `Scans`).
  - XSS-safe DOM builders (`textContent` / `createElement`, validated `http://` or `https://` links).
  - Test isolation via `GAME_TRACKER_DB`, `GAME_TRACKER_COVERS_DIR`, `GAME_TRACKER_SKIP_DOTENV=1`, and `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` pointing to `tmp_path`.

---

## 4. Approaches Considered

### 4.1 Packaging & Configuration
1. **`.env` Config + Optional Local Hook + Self-Contained `./data` Folder (Chosen):** Standard `.env` / env-var configuration with `.env.example`, optional gitignored `start.local.sh` hook, empty `data/games.db` default with `data/nintendo_games.db` fallback, Docker volume `./data:/app/data`, and GitHub Actions CI.
2. *In-App Settings Modal (`data/settings.json`):* Rejected due to extra API/UI surface and secret-exposure risk on LAN binds.
3. *OS User-Data Directories (`~/Library/Application Support/...`):* Rejected because it breaks self-contained `./data/` portability and Docker volume simplicity.

### 4.2 Handling Rejected ("Skipped") Inbox Games
1. **Separate Lightweight `ignored_games` Blocklist Table in Schema v4 (Chosen):** Skipping a game deletes it from `games` (and cleans up its cached cover file) and writes only a tiny fingerprint row in `ignored_games`. Routine imports and IGDB scans deduplicate against both `games` and `ignored_games`. *Why chosen:* Keeps `games`, `total_games`, `All Games`, cover backfill, and filter dropdowns 100% free of unwanted games while still preventing future scans/imports from re-adding rejected titles to Inbox.
2. *Keep `status = 'skipped'` in `games` and filter it out of totals/views/backfill:* Rejected because unwanted game metadata still bloats the `games` table in SQLite.

### 4.3 Release Phasing
1. **Ship All v4 Features (`ignored_games` + IGDB Release Scans + Multi-Platform Release Prep) Before Initial GitHub Release (Chosen):** Fresh GitHub users get `SCHEMA_VERSION = 4` on day one, and post-release work is bug fixes rather than feature/schema churn.
2. *Ship v3 first and follow up with v4 post-release:* Superseded at the author's direction so v1.0 ships complete.

---

## 5. Detailed Design Decisions

### 5.1 Configuration & `.env` Loading (`app/config.py`, `.env.example`, `start`)
- Create `app/config.py` with `parse_dotenv(text: str) -> dict[str, str]` and `load_dotenv_if_present(dotenv_path: Path | str | None = None, *, override: bool = False) -> dict[str, str]` using Python stdlib:
  - Parses `KEY=VALUE` lines (ignoring blank lines, `#` comments, optional leading `export `, inline comments on unquoted values, and matching single/double quotes preserving inner `#` and `=`).
  - Uses `os.environ.setdefault(key, value)` (unless `override=True`) so real environment variables from shell, Docker, CI, or `start.local.sh` always win over `.env`.
  - No-op returning `{}` when `os.environ.get("GAME_TRACKER_SKIP_DOTENV") == "1"` and `dotenv_path is None` so a developer's local `.env` never leaks into `pytest`.
  - Called at module import in `app/db.py`.
- Commit `.env.example` documenting `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, `HOST=127.0.0.1`, `PORT=8765`, `GAME_TRACKER_DB=`, `GAME_TRACKER_COVERS_DIR=`, and `GAME_TRACKER_REPO_URL=`.
- In `./start`: source `$SCRIPT_DIR/start.local.sh` if present (preserving the author's local 1Password helper in gitignored `start.local.sh` before removing it from `start`).

### 5.2 Database Path Resolution & Seeding (`app/db.py`, `app/main.py`, `app/seed.py`)
- **`get_db_path(db_path=None)` & `resolve_default_db_path(data_dir=None)` in `app/db.py`:**
  1. Explicit `db_path` parameter if passed.
  2. `GAME_TRACKER_DB` environment variable if non-empty.
  3. `PROJECT_ROOT / "data" / "games.db"` (`DEFAULT_DB_PATH`) if it exists.
  4. `PROJECT_ROOT / "data" / "nintendo_games.db"` (`LEGACY_DB_PATH`) if it exists.
  5. Otherwise `DEFAULT_DB_PATH` (`data/games.db`) for brand-new installations.
- **Startup (`app/main.py`):**
  - `lifespan` calls `init_db()`, seeds only if `games` is empty **and** `GAME_TRACKER_SEED_ON_EMPTY` points to an existing JSON file (used by `./start --demo`), and starts the scheduled-scan checker thread unless `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` (see companion scan spec §5.7).
- **Seeder CLI (`app/seed.py`):**
  - `python -m app.seed [--file examples/sample_library.json] [--db path/to/db]`.
  - Supports both multi-tab `{"metadata": ..., "tabs": {...}}` (routing `tabs.skipped` into `ignored_games` and generalizing collection tabs beyond `mario_games`) and flat `{"collections": [...], "games": [...], "ignored_games": [...]}` JSON files.
- **Local archiving of personal files:**
  - Move root `seed_data.json` and `HANDOFF.md` into `data/local-archive/` (covered by `data/*` in `.gitignore`), and add `data/.gitkeep`.

### 5.3 Schema v4 & Lightweight `ignored_games` Blocklist (`app/db.py`, `app/importer.py`, `app/main.py`, `app/metadata.py`, `static/*`)

#### Schema & v1/v2/v3 → v4 Migration (`app/db.py`)
- Set `SCHEMA_VERSION = 4` and `VALID_STATUSES = {"inbox", "playing", "to_play", "played"}`.
- `games` DDL in `SCHEMA_SQL`:
  - `status TEXT CHECK (status IN ('inbox', 'playing', 'to_play', 'played') OR status IS NULL)`
  - Omit `date_skipped` from `games`.
- Add `ignored_games` DDL in `SCHEMA_SQL` (alongside `scans` and `scan_runs` from the companion scan spec §5.1):
  ```sql
  CREATE TABLE IF NOT EXISTS ignored_games (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      normalized_title TEXT NOT NULL,
      edition_key TEXT NOT NULL DEFAULT '',
      external_source TEXT,
      external_id TEXT,
      date_skipped TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
      UNIQUE (normalized_title, edition_key)
  );
  CREATE INDEX IF NOT EXISTS idx_ignored_norm_title ON ignored_games(normalized_title);
  CREATE INDEX IF NOT EXISTS idx_ignored_external ON ignored_games(external_source, external_id);
  ```
- **Idempotent migration (`_migrate_games_table_v4(conn)`):**
  - Triggered whenever `games` still allows `'skipped'` in its `sqlite_master` `sql`, still has a `date_skipped` column, or lacks `'played'` / `'playing'` in its `status` `CHECK` constraint (handling v1, v2, and v3 DBs in a single rebuild):
    1. Copy uncollected `status = 'skipped'` rows (`WHERE status = 'skipped' AND NOT EXISTS (SELECT 1 FROM game_collections gc WHERE gc.game_id = games.id)`) into `ignored_games (title, normalized_title, edition_key, external_source, external_id, date_skipped)` via `INSERT OR IGNORE`, defaulting `date_skipped` to `COALESCE(NULLIF(trim(date_skipped), ''), substr(updated_at, 1, 10), strftime('%Y-%m-%d', 'now'))`. Record their local `cover_url` values before rebuild.
    2. Follow the SQLite table-rebuild protocol (`conn.commit()` → `PRAGMA foreign_keys = OFF;` outside transaction → `BEGIN` → `CREATE TABLE games_new` with v4 columns/constraints → copy all rows from `games` **excluding** uncollected `status = 'skipped'` rows, mapping `status` via `CASE WHEN played = 1 THEN 'played' WHEN status = 'skipped' THEN NULL ELSE status END` so collection-linked skipped rows become `status = NULL` collection-only rows → `DROP TABLE games` → `ALTER TABLE games_new RENAME TO games` → recreate indexes → `PRAGMA user_version = 4` → `conn.commit()` → `PRAGMA foreign_keys = ON;` → assert `PRAGMA foreign_key_check` returns no rows).
    3. Delete any recorded local cover files from step 1 that are no longer referenced by any remaining row in `games` via `delete_unused_cover_file`.

#### API & Domain Behavior (`app/main.py`, `app/importer.py`, `app/metadata.py`)
- **Skipping a game (`POST /api/games/{game_id}/skip`):**
  - Looks up `game_id` in `games` (`404` if missing).
  - Upserts `(title, normalized_title, edition_key, external_source, external_id, date_skipped=today_iso())` into `ignored_games`.
  - Deletes `game_id` from `games` (cascading `game_collections`) and deletes any unused local cover file via `delete_unused_cover_file`.
  - Returns `{"ignored": {...}, "deleted_game_id": game_id}`.
- **Managing `ignored_games`:**
  - `GET /api/ignored?q=<optional>`: returns ignored entries ordered by `date_skipped DESC, normalized_title ASC`.
  - `POST /api/ignored`: optional manual blocklist entry `{"title": str, "edition_key": str = ""}`; returns `409` if already present in `games` (use `/api/games/{id}/skip`) or `ignored_games`.
  - `POST /api/ignored/{ignored_id}/restore`: optional body `{"status": "inbox" | "to_play" | "playing" | "played"}` (default `"inbox"`). Inserts a game row into `games` (`title`, `normalized_title`, `edition_key`, `external_source`, `external_id`, `status`, `played`/`date_played` synced if `"played"`, `source_batch=f"Restored from Skipped – {today_iso()}"`), deletes the `ignored_games` row, triggers background cover fetch for the new `game_id`, and returns the new game dict (`409` if a game with that `(normalized_title, edition_key)` already exists in `games`).
  - `DELETE /api/ignored/{ignored_id}`: forgets the ignored entry (`{"deleted": True, "id": ignored_id, "title": ...}`) so future imports/scans may suggest it again.
- **Manual creation & rename interaction (`POST /api/games`, `PATCH /api/games/{id}`):**
  - Manually creating a game via `POST /api/games` (or renaming via `PATCH /api/games/{id}`) automatically deletes any matching entry in `ignored_games` (by `(normalized_title, edition_key)` or non-empty `(external_source, external_id)`) so an intentional user add always un-ignores the title.
- **Metadata search annotation (`app/metadata.py` `_attach_existing_games`):**
  - Annotates candidates already in `games` as today (`existing_game: {"id": id, "title": title, "status": status}`), and if not in `games`, checks `ignored_games` (by `normalized_title` or `(external_source, external_id)`) and sets `existing_game: {"id": None, "ignored_id": id, "title": title, "status": "skipped"}` so the lookup UI can display a `"Skipped"` badge while still allowing the user to select and add it.
- **Import deduplication (`app/importer.py` `import_games`):**
  - Rejects `target_status == "skipped"` with `ValueError` (`target_status` must be in `VALID_STATUSES` or `None`).
  - Checks **both** `games` and `ignored_games` for duplicates by `(normalized_title, edition_key)` and, when incoming `external_source` and `external_id` are both non-empty, by `(external_source, external_id)`:
    - Match in `games` → `skipped_duplicates += 1`, `duplicate_titles.append(title)` (applies `tag_existing_with_collection` links if enabled, never overwrites fields).
    - Match in `ignored_games` → `skipped_duplicates += 1`, `duplicate_titles.append(title)` (never inserts into `games`, never tags collections).
  - Legacy v3 backup & full v4 backup round-trip (`GET /api/export` ↔ `POST /api/import`):
    - `_parse_collections_field` accepts both string identifiers and exported `{"slug": ..., "name": ...}` objects (preferring `slug`).
    - When `POST /api/import` receives a backup export object (`"exported_at"` present and no top-level `"target_status"`, and no explicit `?target_status=` query override — the frontend Import dialog omits `?target_status=` automatically when `"exported_at"` is present in the JSON):
      1. Restore top-level `"collections"` (`INSERT OR IGNORE` preserving `slug`, `name`, `description`, `display_mode`, `sort_order`).
      2. Honor each game row's own `"status"` (`'inbox'`, `'playing'`, `'to_play'`, `'played'`, or `None`) and `"played"` / `"date_played"` sync rules; route any legacy row with `"status": "skipped"` into `ignored_games` (`INSERT OR IGNORE`).
      3. Restore top-level `"ignored_games"` (`INSERT OR IGNORE` when not already in `games` or `ignored_games`) and top-level `"scans"` (`INSERT OR IGNORE` by `name_key`, resolving `target_collection` slug to `collections.id`).
      4. `ImportResult` keeps all existing fields (`inserted`, `skipped_duplicates`, `errors`, `inserted_titles`, `duplicate_titles`, `error_details`) for `games` rows and adds optional `ignored_inserted: int = 0` and `scans_inserted: int = 0`.
    - For normal batch / weekly-scan JSON (`[...]` array or object with `"target_status"`) and CSV imports, `target_status` (default `"inbox"`) continues to apply to all non-skipped rows identically to today (still routing any explicit `"status": "skipped"` row to `ignored_games`).
- **Stats & Export (`app/db.py` `compute_stats`, `app/main.py` `GET /api/export`):**
  - `total_games`, `all`, `missing_covers`, `batches`, and custom `platforms` query `games` only—ignored titles never inflate game counts or cover backfills.
  - `stats["skipped"]` returns `SELECT COUNT(*) FROM ignored_games` for the muted `Skipped` sidebar badge.
  - `GET /api/export` sets `"schema_version": 4` and includes `"collections"`, `"games"`, `"ignored_games"`, and saved `"scans"` (serializing `target_collection` as collection `slug` or `null`, omitting `scan_runs` history).

#### Frontend Updates (`static/index.html`, `static/app.js`, `static/styles.css`)
- Remove `<option value="skipped">Skipped</option>` from `#filter-status` and `#game-status`, and remove `#game-date-skipped-wrap` from the Add/Edit Game modal.
- Update row **Skip** buttons in `Inbox`, `Currently Playing`, and `To Play` to call `POST /api/games/{id}/skip`.
- When `state.view === "skipped"`:
  - Fetch `GET /api/ignored` (with `?q=` search support), hide game-only toolbar filters (`Platform`, `Status`, `Batch`, `Played`, and `Table/Grid` switcher), and render a clean 3-column table (**Title**, **Date Skipped**, **Actions** with `→ Inbox`, `→ To Play`, and `Forget`).

### 5.4 Multi-Platform Canonical List & IGDB Mapping (`app/db.py`, `app/covers.py`, `app/metadata.py`)
- Expand `CANONICAL_PLATFORMS` in `app/db.py`:
  - **PC & Handheld PC:** `"PC"`, `"Mac"`, `"Linux"`, `"Steam Deck"`
  - **Nintendo:** `"Switch 2"`, `"Switch"`, `"Switch / Switch 2"`, `"Wii U"`, `"Wii"`, `"GameCube"`, `"N64"`, `"SNES"`, `"NES"`, `"3DS"`, `"DS"`, `"GBA"`, `"GB/GBC"`
  - **PlayStation:** `"PS5"`, `"PS4"`, `"PS3"`, `"PS2"`, `"PS1"`, `"PS Vita"`, `"PSP"`
  - **Xbox:** `"Xbox Series X|S"`, `"Xbox One"`, `"Xbox 360"`, `"Xbox"`
  - **Sega & Mobile:** `"Dreamcast"`, `"Saturn"`, `"Genesis"`, `"iOS"`, `"Android"`, `"Other"`
- In `compute_stats(conn)`: merge any additional distinct non-null `games.platform` strings from SQLite (case-deduplicated, sorted case-insensitively) immediately before `"Other"`.
- Expand `PLATFORM_TO_IGDB_IDS` (`ALL_KNOWN_IGDB_IDS`) in `app/covers.py`:
  - `PC: {6}`, `Mac: {14}`, `Linux: {3}`, `Steam Deck: {6, 3}`, Nintendo IDs unchanged, `PS1: {7}`, `PS2: {8}`, `PS3: {9}`, `PS4: {48}`, `PS5: {167}`, `PSP: {38}`, `PS Vita: {46}`, `Xbox: {11}`, `Xbox 360: {12}`, `Xbox One: {49}`, `Xbox Series X|S: {169}`, `Genesis: {29}`, `Saturn: {32}`, `Dreamcast: {23}`, `iOS: {39}`, `Android: {34}`.
- Update `map_igdb_platforms(platform_ids, preferred_platform=None)` and `_STORE_AND_PLATFORM_HOSTS` (`nintendo.com`, `nintendo.co.uk`, `nintendo.co.jp`, `playstation.com`, `store.playstation.com`, `xbox.com`, `store.steampowered.com`, `gog.com`, `epicgames.com`) in `app/metadata.py` with modern-first `PLATFORM_PRIORITY` (collapsing `{130, 508}` to `"Switch / Switch 2"` when Switch leads priority).

### 5.5 Shared IGDB Rate Limiter, HTTP 429 Retry & `game_type` Migration (`app/covers.py`, `app/metadata.py`)
- Generalize `IGDBClient._post_games_query(body, token)` into `IGDBClient.query_endpoint(endpoint: str, body: str)` / `_post(endpoint: str, body: str, token: str)` targeting `https://api.igdb.com/v4/<endpoint>`; keep `query_games(body)` as a wrapper calling `query_endpoint("games", body)`.
- Enforce one module-level process-wide rate limiter shared across all threads and `IGDBClient` instances: minimum interval `1/3` second between IGDB API requests (≤ 3 req/s, safely below IGDB's 4 req/s hard limit), with injectable clock/sleep functions for fast deterministic unit tests. (Twitch OAuth token endpoint is separate and not throttled.)
- On HTTP `429`: retry up to 3 times with backoff (`1.0s`, `2.0s`, `4.0s`) before raising `RuntimeError`.
- Replace deprecated `category` with `game_type` in IGDB field lists in `app/covers.py` (`_query_raw`) and `app/metadata.py` (`search_igdb_metadata`), reading `row.get("game_type")` with fallback to `row.get("category")` when scoring main games (`0`).

### 5.6 Branding, Portable Launchers, Docker, CI & Docs
- Branding: `<title>Simple Game Tracker</title>`, `.brand-name` = `"Simple Game Tracker"`, `.brand-sub` = `"Game Library"`, multi-platform placeholders, FastAPI `title="Simple Game Tracker"`, export filename `simple-game-tracker-backup-YYYY-MM-DD.json`, and `get_user_agent()` in `app/covers.py` (`SimpleGameTracker/1.0`, honoring `GAME_TRACKER_USER_AGENT` / `GAME_TRACKER_REPO_URL`).
- Launchers: `./start` (`--no-open`, `--dev`, `--demo`, `--help`, cross-OS browser opener, `uv` → `.venv/bin/uvicorn` → `python3 -m uvicorn`), `Start Simple Game Tracker.command`, and `start.bat`.
- Packaging: `pyproject.toml` (`name = "simple-game-tracker"`, `[dependency-groups] dev = ["pytest>=8.0", "httpx>=0.27"]`), `requirements.txt`, `MIT` `LICENSE`, `Dockerfile` + `compose.yaml` (`./data:/app/data`), `.github/workflows/ci.yml` (running `bash -n`, `node --check`, and `pytest -v` including repo-hygiene checks), and updated `README.md` + `AGENTS.md` covering multi-platform usage, `.env` IGDB setup, the `ignored_games` skip workflow, and configurable IGDB release scans.

---

## 6. Builder Calls (Left to Builder / Settled Defaults)

- **`MIT` License copyright:** `Copyright (c) 2026 Simple Game Tracker Contributors`.
- **Collection-linked skipped rows during v3 → v4 migration:** Converted to `status = NULL` (collection-only) rather than deleted so no user collection ever silently loses a game during migration.
- **Manual `POST /api/games` on a previously skipped title:** Automatically removes the matching tombstone from `ignored_games` rather than throwing a `409`, because an explicit manual add expresses clear user intent to track the game.
- **Legacy v3 & full v4 backup round-trip (`GET /api/export` ↔ `POST /api/import`):** Exported v4 backups include `collections`, `games`, `ignored_games`, and `scans` (without `scan_runs`); re-importing a backup JSON (detected via `"exported_at"`) restores per-row game statuses, collections metadata, `ignored_games`, and `scans` instead of flattening every game back to `inbox`, and routes legacy v3 `"status": "skipped"` rows into `ignored_games`.
- **Tracked `docs/superpowers/` hygiene:** Keep `docs/superpowers/` tracked in Git after scrubbing personal macOS paths, 1Password references, and personal cutover notes so `tests/test_repo_hygiene.py` enforces zero PII across the entire public tree.
