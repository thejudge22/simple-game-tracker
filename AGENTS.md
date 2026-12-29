# AGENTS.md — Nintendo Game Tracker

Guidelines, architecture, and non-negotiable invariants for coding agents working in this repository.

---

## 1. Architecture & File Map

Local macOS app: **Python 3.11+ / FastAPI / built-in `sqlite3` / vanilla HTML+CSS+ES-module JS** (zero Node/npm build step). Dependencies are managed via `uv` (`pyproject.toml` with `[tool.uv] package = false` and synced `.venv`).

| File | Purpose |
| :--- | :--- |
| `app/db.py` | SQLite connection factory (WAL + foreign keys), schema DDL (`SCHEMA_VERSION = 3`), idempotent migrations (including v1/v2 → v3 table rebuild), query/stats helpers, normalization & slugify helpers. |
| `app/models.py` | Pydantic v2 request/response models (`GameStatus`, `PlayStatus`, `DisplayMode`, `GameCreate`, `GameUpdate`, `CollectionCreate`, `CollectionUpdate`, `ImportResult`). |
| `app/importer.py` | Shared JSON & CSV import service (`import_games`, `parse_csv_bytes`) with case-insensitive deduplication and spreadsheet header aliases. |
| `app/seed.py` | Idempotent loader for `seed_data.json` (merges cross-tab overlap `Luigi's Mansion 3` cleanly without double-concatenating notes). |
| `app/main.py` | FastAPI routes, lifespan startup (`init_db()` + seed only if DB is empty), static file serving at `/static` and `/`. |
| `static/index.html` | Semantic HTML5 layout, sidebar navigation, native `<dialog>` modals, `<meta name="color-scheme" content="light dark">` + inline FOUC-prevention script. |
| `static/styles.css` | Light/dark design tokens (`light-dark()` + `prefers-color-scheme` fallback), `@container` responsive stacked table layout, CSS-driven `aria-sort` indicators, Nintendo-inspired accent palette. |
| `static/app.js` | Vanilla ES module client: state, REST calls, view rendering, `Intl.Collator` + chronological `release_date` sorting, inline editing, modals, theme toggle. |
| `tests/test_api.py` | Pytest suite covering static assets, seeding/idempotency, filters, JSON/CSV import dedupe, CRUD & `status`/`played` sync, v1/v2 → v3 migrations, collections lifecycle, and export. |
| `start` | Executable bash launcher (`./start [--no-open]`, `PORT` env override, locates `uv` including `~/.local/bin/uv`, opens browser once `/api/stats` responds). |
| `Start Game Tracker.command` | Double-clickable macOS Finder wrapper around `./start`. |
| `pyproject.toml` / `uv.lock` | `uv` project config (`package = false`) and lockfile. |
| `requirements.txt` | Minimal pip-compatible dependency list (`fastapi`, `uvicorn[standard]`, `python-multipart`). |
| `seed_data.json` | Lossless export of the original Google Sheet (216 tab rows / 215 unique games). Do not alter. |
| `HANDOFF.md` | Original handoff specification. Leave untouched as historical reference. |
| `data/nintendo_games.db` | **Live user database (gitignored).** Never overwrite, reset, or run tests against this file. |

---

## 2. Non-Negotiable Domain Invariants

1. **Minimal table columns:** Do not add `Price`, `Rating`, `Co-op`, or `Physical` fields or UI columns unless explicitly requested.
2. **Deduplication contract:**
   - Uniqueness key is `UNIQUE(normalized_title, edition_key)` where:
     - `normalized_title = " ".join(title.strip().lower().split())`
     - `edition_key = (edition_key or "").strip().lower()` — **never `NULL`** (SQLite treats `NULL != NULL` in unique indexes).
   - `POST /api/import` and `POST /api/import/csv` must deduplicate case-insensitively against **all** rows in `games` (including `played`, `skipped`, and `status IS NULL` collection-only rows).
   - Existing rows are never overwritten or moved back to `inbox` on import. Only add missing `game_collections` links when `tag_existing_with_collection` is true.
3. **`status` ↔ `played` synchronization (v3 schema):**
   - Valid `games.status` values: `'inbox'`, `'playing'`, `'to_play'`, `'played'`, `'skipped'`, or `NULL` (unassigned / collection-only).
   - Setting `status = 'played'` (or `played = True` without explicit conflicting status) forces `status = 'played'`, `played = 1`, defaults `date_played` to today if omitted/null, and clears `date_skipped` (unless explicitly supplied).
   - Setting `status` to anything other than `'played'` forces `played = 0` and clears `date_played` (unless explicitly supplied). Setting `status = 'skipped'` defaults `date_skipped` to today; `'inbox'`, `'playing'`, `'to_play'`, and `None` clear `date_skipped`.
   - Setting `played = False` (without explicit `status`) clears `date_played` and, if the game was `'played'`:
     - **If it belongs to at least one collection** → set `status = NULL` (stays visible in its collection and `All Games`).
     - **If it belongs to no collections** → set `status = 'to_play'` (never leave it orphaned in `All Games`).
   - Always use `model_dump(exclude_unset=True)` in `PATCH /api/games/{id}` so omitted fields are preserved while explicit `null` clears them.
4. **Many-to-many collections:**
   - Collections are orthogonal to `status`. A collection view always displays **all** linked games (`to_play`, `played`, `skipped`, `inbox`, and `NULL`) unless the user applies a filter.
   - Adding a collection game to `To Play` updates `status` on the existing row; never duplicate the row.
   - Deleting a collection removes only the `collections` row and `game_collections` links; games remain intact.
5. **Sidebar structure:**
   - **Library:** `Inbox`, `Currently Playing`, `To Play`.
   - **Collections:** dynamic list + `+` button.
   - **Archive:** `Played`, `Skipped`, `All Games` (all muted).

---

## 3. SQLite & Migration Rules

- Every connection must enable `PRAGMA foreign_keys = ON;` and `PRAGMA journal_mode = WAL;`.
- Always protect **`data/nintendo_games.db`** (or `data/games.db`). It holds real user-curated game data.
- Track schema changes with `SCHEMA_VERSION` and `PRAGMA user_version` in `app/db.py`. Keep migrations idempotent.
- Because SQLite cannot alter `CHECK` constraints in place:
  - Commit any pending transaction, run `PRAGMA foreign_keys = OFF;` **outside** the transaction, rebuild the table (`games_new` → copy → drop → rename → recreate indexes → update `user_version`), commit, re-enable `PRAGMA foreign_keys = ON;`, and assert `PRAGMA foreign_key_check` returns no rows.
- Always isolate tests by setting `GAME_TRACKER_DB` to a `tmp_path` file (see `tests/test_api.py`).

---

## 4. Frontend Coding Standards

- **Zero build step:** Keep `static/index.html`, `static/styles.css`, and `static/app.js` framework-free vanilla HTML/CSS/ES modules.
- **XSS safety:** Render user data (`title`, `notes`, `genre_tags`, `source_batch`, collection names, import report lists) with `textContent` / DOM element builders—never unsanitized `innerHTML`. Validate external `link` URLs start with `http://` or `https://` before creating `<a href>`.
- **Accessibility & Modern Web Guidance patterns:**
  - Keep `<meta name="color-scheme" content="light dark">` + inline FOUC-prevention script; pair `light-dark()` tokens with `@media (prefers-color-scheme: dark)` fallback.
  - Use native `<dialog closedby="any" aria-labelledby="...">` opened with `showModal()`, `overscroll-behavior: contain` on `dialog:modal` and `dialog::backdrop`, do **not** add `role="dialog"` or `aria-modal`, scope `display` to `dialog[open]`, and keep the `pointerdown`/`pointerup` light-dismiss fallback for Safari.
  - Keep `<div tabindex="0" role="region" aria-labelledby="table-caption" class="table-wrapper">` with `@container` stacked layout on narrow screens.
  - Put `<button type="button">` inside sortable `<th scope="col">`; apply `aria-sort` to the active `<th>` only; announce sort changes via `#sort-status` (`role="status"`).
  - Keep bidirectional sync between `#game-status`, `#game-played`, and `#game-date-played` in the Add/Edit Game modal.

---

## 5. Phase 2 Future-Ready Hooks (Already in Schema)

These nullable/defaulted columns already exist in `app/db.py` (no UI yet) to support future evolution inspired by Simone Montalto's *Game Tracker* app:
- `games.play_status` (`'unplayed' | 'playing' | 'completed' | 'dropped' | 'on_hold' | NULL`)
- `games.cover_url`
- `games.external_source`, `games.external_id` (indexed by `idx_games_external`)
- `collections.display_mode` (`'table' | 'grid'`, default `'table'`), `collections.sort_order`
- `game_collections.position`

Planned Phase 2 additions (when requested):
- `games.company` (developer/publisher subtitle) and `collections.color` / `collections.icon`.
- Optional 3-column cover-art card grid view per collection/list.
- Ad-hoc game search & add via IGDB (or RAWG).
- Multi-platform support beyond Nintendo (`PC`, `Mac`, etc.) and a `Statistics` view.

---

## 6. Verification Checklist

Run these after changes before reporting completion:

```sh
node --check static/app.js
bash -n start "Start Game Tracker.command"
uv run --offline --with httpx --with pytest python -m pytest -v
```

If dependencies change, run `uv sync` and keep `requirements.txt` in sync with `pyproject.toml`. If schema changes, verify migration against a synthetic previous-version SQLite DB in `tests/test_api.py` and confirm `PRAGMA user_version` and `PRAGMA foreign_key_check` on `data/nintendo_games.db`.
