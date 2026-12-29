# AGENTS.md — Simple Game Tracker

Guidelines, architecture, and non-negotiable invariants for coding agents working in this repository.

---

## 1. Architecture & File Map

Local-first, cross-platform app: **Python 3.11+ / FastAPI / built-in `sqlite3` / vanilla HTML+CSS+ES-module JS** (zero Node/npm build step). Dependencies are managed via `uv` (`pyproject.toml` with `[tool.uv] package = false`).

| File | Purpose |
| :--- | :--- |
| `app/config.py` | Stdlib `.env` parser/loader (`parse_dotenv`, `load_dotenv_if_present`; skipped when `GAME_TRACKER_SKIP_DOTENV=1`). |
| `app/db.py` | SQLite connection factory (WAL + foreign keys), schema DDL (`SCHEMA_VERSION = 4`), idempotent v1/v2/v3 → v4 migration, `resolve_default_db_path` (`data/games.db` with `data/nintendo_games.db` fallback), expanded multi-platform `CANONICAL_PLATFORMS`, custom DB platform merging, query/stats helpers. |
| `app/models.py` | Pydantic v2 models (`GameStatus`, `PlayStatus`, `DisplayMode`, `GameCreate`, `GameUpdate`, `CollectionCreate`, `CollectionUpdate`, `IgnoredCreate`, `IgnoredRestore`, `ImportResult`, `ScanWindow`, `ScanFilters`, `ScanCreate`, `ScanUpdate`, `ScanPreviewRequest`). |
| `app/importer.py` | Shared JSON & CSV import service (`import_games`, `parse_csv_bytes`) with case-insensitive & `(external_source, external_id)` deduplication across both `games` and `ignored_games`, `{slug, name}` collection parsing, and `preserve_row_status` for full v4 backup restores. |
| `app/covers.py` | Hybrid cover service, local cover cache (`/covers/<hash>.<ext>`), expanded multi-platform `PLATFORM_TO_IGDB_IDS`, `get_user_agent()`, process-wide ≤ 3 req/s `_IGDBRateLimiter`, HTTP 429 retry, `IGDBClient.query_endpoint`, and `game_type` queries. |
| `app/metadata.py` | Multi-platform IGDB + Wikipedia metadata lookup (`PLATFORM_PRIORITY`, `map_igdb_platforms`, `_STORE_AND_PLATFORM_HOSTS`) and `_attach_existing_games` (including `ignored_games`). |
| `app/scan.py` | Configurable IGDB release scan engine: 24h option cache, authoritative single-release `matches()`, mapping, in-memory pagination, `preview_scan`, `run_scan`, `export_scan_payload`, atomic `run_due_scans`, `ScanScheduler`, and `python -m app.scan` CLI. |
| `app/seed.py` | Idempotent seeder supporting both multi-tab and flat JSON formats (`--file`, `--db`). |
| `app/main.py` | FastAPI routes, lifespan startup (`init_db()`, optional `GAME_TRACKER_SEED_ON_EMPTY`, `ScanScheduler`), static serving, `/api/games/{id}/skip`, `/api/ignored*`, `/api/scan-options`, `/api/scans*`, full v4 `/api/export` ↔ `/api/import`. |
| `static/index.html` | Semantic HTML5 layout, sidebar navigation, native `<dialog>` modals (including `#scans-dialog`), `<meta name="color-scheme" content="light dark">` + inline FOUC-prevention script. |
| `static/styles.css` | Light/dark design tokens (`light-dark()` + `prefers-color-scheme` fallback), `@container` responsive table layout, CSS-driven `aria-sort` indicators, Scans dialog styles. |
| `static/app.js` | Vanilla ES module client: state, REST calls, table/grid rendering, compact 3-column `Skipped` (`ignored_games`) view, backup-aware JSON import, Scans Filter Builder & Preview UI, modals, theme toggle. |
| `tests/` | `test_api.py`, `test_config.py`, `test_repo_hygiene.py`, `test_scan.py`, `test_launchers.py`, and `fixtures/seed_fixture.json`. |
| `start` / `Start Simple Game Tracker.command` / `start.bat` | Cross-platform launchers (`--no-open`, `--dev`, `--demo`, `--help`, optional gitignored `start.local.sh` hook). |
| `examples/sample_library.json` | Clean public multi-platform demo library used by `--demo`. |
| `data/games.db` (or legacy `data/nintendo_games.db`) | **Live user database (gitignored).** Never overwrite, reset, or run tests against this file. |

---

## 2. Non-Negotiable Domain Invariants

1. **Minimal table columns:** Do not add `Price`, `Rating`, `Co-op`, or `Physical` fields or UI columns unless explicitly requested.
2. **Deduplication contract (v4):**
   - Uniqueness key in both `games` and `ignored_games` is `UNIQUE(normalized_title, edition_key)` where `normalized_title = " ".join(title.strip().lower().split())` and `edition_key = (edition_key or "").strip().lower()` (**never `NULL`**).
   - Routine imports and IGDB scans deduplicate against **both** `games` and `ignored_games` by `(normalized_title, edition_key)` and non-empty `(external_source, external_id)`.
   - Existing rows are never overwritten or moved back to `inbox` on import. Titles in `ignored_games` are never re-added by imports or scans.
   - Manual `POST /api/games` or rename via `PATCH /api/games/{id}` automatically deletes any matching tombstone in `ignored_games`.
3. **`status` ↔ `played` synchronization (v4 schema):**
   - Valid `games.status` values: `'inbox'`, `'playing'`, `'to_play'`, `'played'`, or `NULL` (collection-only). `'skipped'` lives exclusively in `ignored_games`.
   - Setting `status = 'played'` (or `played = True`) forces `status = 'played'`, `played = 1`, and defaults `date_played` to today if omitted/null.
   - Setting `status` to anything else forces `played = 0` and clears `date_played` (unless explicitly supplied).
   - Setting `played = False` (without explicit `status`) clears `date_played` and, if the game was `'played'`:
     - **With ≥ 1 collection** → `status = NULL`.
     - **With no collections** → `status = 'to_play'`.
   - Always use `model_dump(exclude_unset=True)` in `PATCH` endpoints.
4. **Many-to-many collections:** Collections are orthogonal to `status`; deleting a collection removes only the collection and its join rows (and sets `scans.target_collection_id = NULL`), leaving games intact.
5. **Sidebar structure:** **Library** (`Inbox`, `Currently Playing`, `To Play`), **Collections** (dynamic list + `+`), **Archive** (`Played`, `Skipped`, `All Games` — all muted).
6. **IGDB release scans:** Zero hardcoded content exclusions; all filtering comes from user-configured `ScanFilters`. Every IGDB request goes through `IGDBClient.query_endpoint` and the process-wide ≤ 3 req/s rate limiter. Mid-pagination errors import zero partial rows.

---

## 3. SQLite & Migration Rules

- Every connection enables `PRAGMA foreign_keys = ON;` and `PRAGMA journal_mode = WAL;`.
- Always protect live **`data/games.db`** / **`data/nintendo_games.db`** and **`data/covers/`**.
- Track schema changes with `SCHEMA_VERSION` (`4`) and `PRAGMA user_version` in `app/db.py`. Keep migrations idempotent.
- Table rebuilds commit any pending transaction, run `PRAGMA foreign_keys = OFF;` **outside** the transaction, rebuild, recreate indexes, update `user_version`, commit, re-enable `PRAGMA foreign_keys = ON;`, and assert `PRAGMA foreign_key_check` returns no rows.
- Always isolate tests via `GAME_TRACKER_DB`, `GAME_TRACKER_COVERS_DIR`, `GAME_TRACKER_AUTO_FETCH_COVERS=0`, `GAME_TRACKER_SKIP_DOTENV=1`, and `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` pointing to `tmp_path`.

---

## 4. Frontend Coding Standards

- **Zero build step:** Keep `static/index.html`, `static/styles.css`, and `static/app.js` framework-free vanilla HTML/CSS/ES modules.
- **XSS safety:** Render all user and IGDB data via `textContent` / DOM element builders — never unsanitized `innerHTML`. Validate external `link` URLs start with `http://` or `https://`.
- **Accessibility & Modern Web Guidance patterns:**
  - Keep `<meta name="color-scheme" content="light dark">` + inline FOUC-prevention script; pair `light-dark()` tokens with `@media (prefers-color-scheme: dark)` fallback.
  - Use native `<dialog closedby="any" aria-labelledby="...">` opened with `showModal()`, `overscroll-behavior: contain` on `dialog:modal` and `dialog::backdrop`, do **not** add `role="dialog"` or `aria-modal`, scope `display` to `dialog[open]`, and keep the `pointerdown`/`pointerup` light-dismiss fallback for Safari.
  - Keep `<div tabindex="0" role="region" aria-labelledby="table-caption" class="table-wrapper">` with `@container` stacked layout on narrow screens.
  - Put `<button type="button">` inside sortable `<th scope="col">`; apply `aria-sort` to the active `<th>` only; announce sort changes via `#sort-status` (`role="status"`).
  - Keep bidirectional sync between `#game-status`, `#game-played`, and `#game-date-played` in the Add/Edit Game modal.

---

## 5. Verification Checklist

```sh
node --check static/app.js
bash -n start "Start Simple Game Tracker.command"
uv run --offline --with httpx --with pytest python -m pytest -v
```

Keep `requirements.txt` runtime dependencies in sync with `pyproject.toml`. Never commit `.env`, `start.local.sh`, `data/*` (except `data/.gitkeep`), or personal identifiers (`tests/test_repo_hygiene.py` enforces this).
