# Simple Game Tracker v1.0 (Schema v4, Multi-Platform, Lightweight Ignore List & IGDB Scans) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the workspace into **Simple Game Tracker** v1.0 (`SCHEMA_VERSION = 4`)—shipping multi-platform support, `.env` configuration, the lightweight `ignored_games` blocklist (removing skipped rows from `games`), configurable user-filtered IGDB release scans (UI + CLI + scheduler + shared rate limiter), cross-platform launchers, Docker, CI, and public documentation before the initial GitHub release.

**Architecture:** Introduce stdlib `.env` loading (`app/config.py`) and a gitignored `start.local.sh` hook; upgrade SQLite to `SCHEMA_VERSION = 4` (`app/db.py`), migrating uncollected `status = 'skipped'` rows out of `games` into a minimal `ignored_games` table while adding `scans` and `scan_runs` tables and defaulting fresh installs to an empty `data/games.db` (with automatic `data/nintendo_games.db` fallback); generalize `IGDBClient` with a process-wide ≤ 3 req/s rate limiter, HTTP 429 retry, multi-platform mappings, and `app/scan.py` (authoritative local filter matching, dry-run preview, atomic scheduled runs, and CLI); and package the repository with portable launchers, Docker, MIT license, and GitHub Actions CI.

**Tech Stack:** Python 3.11+, FastAPI, stdlib `sqlite3` (WAL + foreign keys), stdlib `urllib.request`, zero-build vanilla HTML5 / CSS3 (`light-dark()` + `prefers-color-scheme` fallback) / ES modules, `uv` / `pip`, Docker, GitHub Actions, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-29-simple-game-tracker-github-release-design.md` and `docs/superpowers/specs/2026-12-29-igdb-release-scan-design.md`

## Global Constraints

- Zero Node/npm build step; keep `static/index.html`, `static/styles.css`, and `static/app.js` framework-free vanilla HTML5, CSS3, and ES modules following `AGENTS.md` §4 (`<dialog closedby="any" aria-labelledby>`, `showModal()`, `overscroll-behavior: contain`, no `role="dialog"` or `aria-modal`, XSS-safe `textContent` / DOM builders, validated `http://` or `https://` links).
- Runtime Python dependencies remain strictly `fastapi>=0.115`, `uvicorn[standard]>=0.30`, and `python-multipart>=0.0.9` (`pytest>=8.0` and `httpx>=0.27` in `[dependency-groups] dev` only).
- SQLite `SCHEMA_VERSION = 4`; valid `games.status` values are `'inbox'`, `'playing'`, `'to_play'`, `'played'`, or `NULL` (collection-only); do not add `Price`, `Rating`, `Co-op`, or `Physical` columns to `games`.
- Never overwrite, delete, or run tests against live `data/nintendo_games.db` or `data/covers/*`; isolate every test via `GAME_TRACKER_DB`, `GAME_TRACKER_COVERS_DIR`, `GAME_TRACKER_SKIP_DOTENV=1`, and `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` pointing to `tmp_path`, with zero live network requests in tests.
- Zero personal macOS home-directory paths, Google Sheet/Doc IDs or URLs, personal notes, or 1Password vault/Keychain identifiers in any tracked file (hygiene tests must match generic regex patterns rather than embedding private vault names).
- IGDB release scans impose zero hardcoded content exclusions (no implicit DLC filter or hype floor); every restriction comes from user-configured `ScanFilters`, existing `games` rows are never overwritten (no TBD date updates), and titles in `ignored_games` are never re-added to `games` by imports or scans.

## Review Focus

1. **Collection-linked skipped rows & local cover cleanup during v3 → v4 migration (Task 3):** Migrating a v3 DB where one `status = 'skipped'` game has a local `/covers/<hash>.jpg` file and no collections while another `status = 'skipped'` game belongs to a collection must move only the uncollected game into `ignored_games` (deleting its now-unused cover file) and keep the collection-linked game in `games` with `status = NULL` and intact `game_collections` links.
2. **Full v4 backup export → import round-trip without flattening statuses to `inbox` (Task 4 & Task 6):** Importing a `GET /api/export` JSON payload (`"exported_at"` present without `"target_status"` or explicit `?target_status=` query override) must restore per-row game `status` (`played`, `playing`, `to_play`, `inbox`, `None`), `collections` metadata (`description`, `display_mode`, `sort_order`), `ignored_games`, and saved `scans` (resolving `target_collection` slug → `collections.id`) without stringifying `row["collections"]` `{slug, name}` objects.
3. **IGDB multi-valued `release_dates` false positives in release scans (Task 6):** A game whose PC release falls outside the window and whose PS5 release falls inside the window must be **excluded** by a Switch-only scan—`matches()` must verify that a **single** `release_dates` entry satisfies `platform_ids`, `window`, and `release_region_ids` together.
4. **Concurrent scheduled/CLI scan claims & mid-pagination IGDB failures (Task 6):** Simultaneous `run_due_scans()` calls must execute a due scan at most once via atomic `last_run_at` DB claiming, and an IGDB HTTP error mid-pagination must import zero partial rows into `games`, record `status = 'error'` in `scan_runs`, and roll back `last_run_at` so the next due check retries.
5. **Personal files, 1Password URIs, or `.env` leaking into Git or unit tests (Task 1 & Task 2):** `.gitignore` must exclude `data/*` (except `!data/.gitkeep`), `.env*` (except `!.env.example`), and `start.local.sh`; zero non-ignored files may contain macOS home paths, 1Password URIs/Keychain lookups, or private Google Sheet/Doc URLs; and `GAME_TRACKER_SKIP_DOTENV=1` must block implicit `.env` loading during `pytest`.

## File Structure

- **Created:**
  - `app/config.py` — Stdlib `.env` parser and environment loader (`parse_dotenv`, `load_dotenv_if_present`).
  - `app/scan.py` — IGDB option-list fetcher (24h cache), `matches()`, IGDB-to-import mapper, `preview_scan()`, `run_scan()`, `export_scan_payload()`, `run_due_scans()`, `ScanScheduler`, and `python -m app.scan` CLI.
  - `.env.example` — Template for optional IGDB credentials and server/path overrides.
  - `data/.gitkeep` — Preserves empty `data/` folder in clones while ignoring `data/*`.
  - `start.local.sh` — Gitignored local hook preserving the author's existing 1Password credential lookup on this Mac.
  - `examples/sample_library.json` — Clean public multi-platform demo library (`collections`, `games`, `ignored_games`).
  - `tests/fixtures/seed_fixture.json` — Deterministic synthetic multi-platform multi-tab seed fixture (`inbox`, `to_play`, `skipped` → `ignored_games`, `favorites` collection with cross-tab merge).
  - `tests/test_repo_hygiene.py` — `.gitignore` and PII/secret-leak tests.
  - `tests/test_config.py` — `.env` parsing, precedence, and `GAME_TRACKER_SKIP_DOTENV` tests.
  - `tests/test_scan.py` — Unit, API, scheduler, backup round-trip, and CLI tests for IGDB release scans.
  - `tests/test_launchers.py` — Launcher script syntax, flags, and release-file presence tests.
  - `start.bat`, `LICENSE`, `Dockerfile`, `compose.yaml`, `.github/workflows/ci.yml` — Cross-platform packaging, MIT license, Docker, and GitHub Actions CI.
- **Moved / Renamed:**
  - `seed_data.json` → `data/local-archive/seed_data.json` (gitignored).
  - `HANDOFF.md` → `data/local-archive/HANDOFF.md` (gitignored).
  - `Start Game Tracker.command` → `Start Simple Game Tracker.command`.
- **Modified:**
  - `.gitignore` — Ignore `data/*` (`!data/.gitkeep`), `.env`, `.env.*` (`!.env.example`), `start.local.sh`.
  - `app/db.py` — `SCHEMA_VERSION = 4` (`games` without `'skipped'`/`date_skipped`, `ignored_games`, `scans`, `scan_runs`), `_migrate_games_table_v4`, `DEFAULT_DB_PATH`/`LEGACY_DB_PATH` resolution, expanded `CANONICAL_PLATFORMS`, custom DB platform merging, and v4 `compute_stats()`.
  - `app/models.py` — v4 `GameStatus` (no `"skipped"`), `IgnoredCreate`, `IgnoredRestore`, extended `ImportResult`, and `ScanWindow` / `ScanFilters` / `ScanCreate` / `ScanUpdate` / `ScanPreviewRequest`.
  - `app/importer.py` — Deduplicate against both `games` and `ignored_games` (by `(normalized_title, edition_key)` and `(external_source, external_id)`), handle `{slug, name}` collection objects, route `"status": "skipped"` rows to `ignored_games`, and support `preserve_row_status` for backup restores.
  - `app/seed.py` — Route `tabs.skipped` and `ignored_games` into `ignored_games`, generalize multi-tab collection seeding, support flat sample JSON, and add `--file` / `--db` CLI flags.
  - `app/covers.py` — Expanded `PLATFORM_TO_IGDB_IDS` (`ALL_KNOWN_IGDB_IDS`), `get_user_agent()`, process-wide ≤ 3 req/s `_IGDBRateLimiter` + HTTP 429 retry, `IGDBClient.query_endpoint(endpoint, body_str)`, and `game_type` replacing deprecated `category`.
  - `app/metadata.py` — Multi-platform `PLATFORM_PRIORITY`, `map_igdb_platforms`, `_STORE_AND_PLATFORM_HOSTS`, `game_type`, and `_attach_existing_games` `ignored_games` annotation.
  - `app/main.py` — `Simple Game Tracker` branding, conditional `GAME_TRACKER_SEED_ON_EMPTY` + `ScanScheduler` lifespan, `/api/games/{id}/skip`, `/api/ignored*`, `/api/scan-options`, `/api/scans*`, and full v4 backup `/api/export` ↔ `/api/import`.
  - `static/index.html`, `static/styles.css`, `static/app.js` — Rebrand UI, compact 3-column `Skipped` (`ignored_games`) view, backup-aware JSON import, and `#scans-dialog` Filter Builder + Preview + Run History UI.
  - `start`, `pyproject.toml`, `requirements.txt`, `README.md`, `AGENTS.md`, `docs/superpowers/**`, `tests/test_api.py`.

---

### Task 1: Repository Hygiene, Personal File Archival & Git Initialization

**Files:**
- Modify: `.gitignore`
- Create: `data/.gitkeep`
- Create: `start.local.sh` (gitignored)
- Move: `seed_data.json` → `data/local-archive/seed_data.json`
- Move: `HANDOFF.md` → `data/local-archive/HANDOFF.md`
- Modify: `start:49-61`
- Modify: `AGENTS.md`
- Modify: `docs/superpowers/plans/2026-12-27-game-cover-thumbnails.md`
- Modify: `docs/superpowers/specs/2026-12-27-game-cover-thumbnails-design.md`
- Test: `tests/test_repo_hygiene.py`

**Interfaces:**
- Consumes: Existing workspace files and `start` 1Password wrapper (`start:49-61`).
- Produces: Gitignored `data/*` (except `!data/.gitkeep`), gitignored `start.local.sh` exporting `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` via local `op` CLI when unset, PII-free tracked files, and an initialized `main` Git repository.

- [ ] **Step 1: Write the failing hygiene test in `tests/test_repo_hygiene.py`**

```python
from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATTERNS = [
    re.compile(r"/" + r"Users/[A-Za-z0-9._-]+"),
    re.compile(r"OP_SERVICE_ACCOUNT" + r"_TOKEN"),
    re.compile(r"\bop:" + r"//[^\s\"']+"),
    re.compile(r"find-generic-" + r"password"),
    re.compile(r"docs\.google\.com/" + r"(?:spreadsheets|document)/d/"),
    re.compile(r"drive\.google\.com/" + r"file/d/"),
]

SKIP_DIRS = {".git", ".venv", "data", "__pycache__", ".pytest_cache"}
SKIP_FILES = {".env", "start.local.sh", ".DS_Store"}


def test_repo_hygiene_gitignore_and_no_personal_leaks():
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for required_rule in ("data/*", "!data/.gitkeep", ".env", "!.env.example", "start.local.sh"):
        assert required_rule in gitignore, f"Missing .gitignore rule: {required_rule}"

    assert (PROJECT_ROOT / "data" / ".gitkeep").is_file()
    assert not (PROJECT_ROOT / "seed_data.json").exists()
    assert not (PROJECT_ROOT / "HANDOFF.md").exists()

    offenders: list[str] = []
    for path in PROJECT_ROOT.rglob("*"):
        rel = path.relative_to(PROJECT_ROOT)
        if any(part in SKIP_DIRS for part in rel.parts) or rel.name in SKIP_FILES:
            continue
        if not path.is_file() or rel == Path("tests/test_repo_hygiene.py"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in FORBIDDEN_PATTERNS:
            if pat.search(text):
                offenders.append(f"{rel}: matched {pat.pattern}")

    assert offenders == [], "Personal/secret identifiers found in public files:\n" + "\n".join(offenders)
```

- [ ] **Step 2: Run the hygiene test to verify it fails**

Run: `uv run --offline --with pytest python -m pytest tests/test_repo_hygiene.py -v`
Expected: FAIL (missing `.gitignore` entries, `seed_data.json` / `HANDOFF.md` in root, forbidden patterns in `start`, `AGENTS.md`, and Dec 27 `docs/superpowers/` files).

- [ ] **Step 3: Enforce `.gitignore`, archive personal files, extract `start.local.sh`, and scrub tracked references**

1. Update `.gitignore` with `data/*`, `!data/.gitkeep`, `.env`, `.env.*`, `!.env.example`, `start.local.sh`, `.venv/`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.DS_Store`.
2. Create `data/.gitkeep` and `data/local-archive/`; move `seed_data.json` and `HANDOFF.md` into `data/local-archive/` (do not touch `data/nintendo_games.db` or `data/covers/`).
3. Move the 1Password/Keychain credential lookup out of `start` into gitignored `start.local.sh` so `start.local.sh` exports `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` via `op read` when unset (without `exec`), and replace `start` lines 49–61 with `if [[ -f "$SCRIPT_DIR/start.local.sh" ]]; then source "$SCRIPT_DIR/start.local.sh"; fi`.
4. Scrub macOS home paths, personal names, and 1Password vault/URI references from `AGENTS.md`, `docs/superpowers/plans/2026-12-27-game-cover-thumbnails.md`, and `docs/superpowers/specs/2026-12-27-game-cover-thumbnails-design.md`, replacing them with generic `IGDB_CLIENT_ID` / `IGDB_CLIENT_SECRET` environment wording.

- [ ] **Step 4: Run `tests/test_repo_hygiene.py` to verify it passes**

Run: `uv run --offline --with pytest python -m pytest tests/test_repo_hygiene.py -v`
Expected: PASS

- [ ] **Step 5: Initialize Git repository, verify `git status` excludes `data/` & `start.local.sh`, and commit**

```bash
if [ ! -d .git ]; then git init -b main; fi
git status --short
git add .gitignore data/.gitkeep start AGENTS.md docs/ tests/test_repo_hygiene.py
git commit -m "chore: enforce gitignore hygiene and scrub personal references"
```

---

### Task 2: Stdlib `.env` Loader & `.env.example`

**Files:**
- Create: `app/config.py`
- Create: `.env.example`
- Modify: `app/db.py:1-20`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `PROJECT_ROOT = Path(__file__).resolve().parent.parent`
- Produces:
  - `app.config.parse_dotenv(text: str) -> dict[str, str]`
  - `app.config.load_dotenv_if_present(dotenv_path: Path | str | None = None, *, override: bool = False) -> dict[str, str]` (no-op returning `{}` when `os.environ.get("GAME_TRACKER_SKIP_DOTENV") == "1"` and `dotenv_path is None`).

- [ ] **Step 1: Write failing `.env` unit tests in `tests/test_config.py`**

```python
from __future__ import annotations

from app.config import load_dotenv_if_present, parse_dotenv


def test_dotenv_loader_parsing_precedence_and_skip_flag(tmp_path, monkeypatch):
    raw = """
    # Comment line
    export IGDB_CLIENT_ID="abc#123=xyz" # trailing comment
    IGDB_CLIENT_SECRET='secret with spaces'
    PORT=9001 # inline comment
    EMPTY_VAL=
    """
    assert parse_dotenv(raw) == {
        "IGDB_CLIENT_ID": "abc#123=xyz",
        "IGDB_CLIENT_SECRET": "secret with spaces",
        "PORT": "9001",
        "EMPTY_VAL": "",
    }

    env_file = tmp_path / ".env"
    env_file.write_text(raw, encoding="utf-8")

    monkeypatch.setenv("PORT", "7777")
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("GAME_TRACKER_SKIP_DOTENV", raising=False)

    loaded = load_dotenv_if_present(env_file)
    assert loaded["IGDB_CLIENT_ID"] == "abc#123=xyz"
    assert loaded["PORT"] == "7777"

    monkeypatch.setenv("GAME_TRACKER_SKIP_DOTENV", "1")
    assert load_dotenv_if_present() == {}
```

- [ ] **Step 2: Run `tests/test_config.py` to verify it fails**

Run: `uv run --offline --with pytest python -m pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.config'`

- [ ] **Step 3: Implement `app/config.py`, invoke `load_dotenv_if_present()` in `app/db.py`, and create `.env.example`**

- Implement `parse_dotenv` and `load_dotenv_if_present` in `app/config.py` (default path `PROJECT_ROOT / ".env"`, `os.environ.setdefault` unless `override=True`).
- Call `load_dotenv_if_present()` at module import time in `app/db.py`.
- Create `.env.example` documenting `IGDB_CLIENT_ID=`, `IGDB_CLIENT_SECRET=`, `HOST=127.0.0.1`, `PORT=8765`, `GAME_TRACKER_DB=`, `GAME_TRACKER_COVERS_DIR=`, and `GAME_TRACKER_REPO_URL=`.

- [ ] **Step 4: Run `tests/test_config.py` and `tests/test_repo_hygiene.py`**

Run: `uv run --offline --with pytest python -m pytest tests/test_config.py tests/test_repo_hygiene.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/config.py app/db.py .env.example tests/test_config.py
git commit -m "feat: add stdlib dotenv loader and .env.example"
```

---

### Task 3: Schema v4 (`ignored_games`, `scans`, `scan_runs`), DB Path Fallback & Generalized Seeder

**Files:**
- Create: `tests/fixtures/seed_fixture.json`
- Create: `examples/sample_library.json`
- Modify: `app/db.py`
- Modify: `app/models.py:1-53`
- Modify: `app/seed.py`
- Modify: `app/main.py:53-65, 125-377`
- Modify: `app/importer.py:114-230`
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes: `app.config.load_dotenv_if_present`, `app.covers.delete_unused_cover_file`
- Produces:
  - `app.db.SCHEMA_VERSION = 4`, `app.db.VALID_STATUSES = {"inbox", "playing", "to_play", "played"}`
  - Tables in `SCHEMA_SQL`: `games` (v4, no `'skipped'` status and no `date_skipped` column), `collections`, `game_collections`, `ignored_games`, `scans`, `scan_runs`.
  - `app.db.DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "games.db"`, `LEGACY_DB_PATH = PROJECT_ROOT / "data" / "nintendo_games.db"`, `DEFAULT_SEED_PATH = PROJECT_ROOT / "examples" / "sample_library.json"`
  - `app.db.resolve_default_db_path(data_dir: Path | None = None) -> Path` and `get_db_path(db_path: Path | str | None = None) -> Path`
  - `app.seed.seed_database(db_path: Path | str | None = None, seed_path: Path | str | None = None) -> dict[str, Any]` (supports multi-tab `tabs.skipped` → `ignored_games` + arbitrary collection tabs, and flat `{"collections": [...], "games": [...], "ignored_games": [...]}`; CLI `python -m app.seed --file <path> --db <path>`).

- [ ] **Step 1: Create `tests/fixtures/seed_fixture.json` & `examples/sample_library.json`, and write failing v4 schema/migration/path tests in `tests/test_api.py`**

1. Create `tests/fixtures/seed_fixture.json`:
   - `metadata.collections_seed`: `[{"slug": "favorites", "name": "Favorites", "description": "All-time favorite games across platforms."}]`
   - `tabs.inbox`: 1 game (`"Hades II"`, `"PC"`)
   - `tabs.to_play`: 3 games (`"Chrono Trigger"` on `"SNES"`, `"Astro Bot"` on `"PS5"`, `"Hollow Knight"` on `"Switch"` with `release_date: "2018"` and note `"Metroidvania backlog"`)
   - `tabs.skipped`: 2 entries (`"Forspoken"` on `"PS5"`, `date_skipped: "2026-12-01"`; `"Redfall"` on `"Xbox Series X|S"`, `date_skipped: "2026-12-01"`) → seeded into `ignored_games` (NOT `games`!)
   - `tabs.favorites`: 3 games (`"Hollow Knight"` overlapping `to_play` with `release_date: "2018-06-12"`, `link: "https://en.wikipedia.org/wiki/Hollow_Knight"`, note `"Team Cherry classic"`; plus collection-only `"Portal 2"` on `"PC"` and `"Super Mario World"` on `"SNES"`).
   - Expected counts: `total_games == 6` (`inbox == 1`, `to_play == 3`, `unassigned == 2`), `skipped == 2` (in `ignored_games`), `favorites == 3`.
2. Create `examples/sample_library.json` in flat format (`{"collections": [...], "games": [...], "ignored_games": [...]}`) with 10 multi-platform classics across `PC`, `PS5`, `Switch`, `Xbox Series X|S`, `Steam Deck`, and `SNES`, plus 1 sample `ignored_games` entry.
3. In `tests/test_api.py`, set `GAME_TRACKER_SKIP_DOTENV=1` and `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` in the `client` fixture, seed from `tests/fixtures/seed_fixture.json`, update v3 `215`-row / `status="skipped"` fixture assertions to v4, and add:

```python
def test_v3_to_v4_migration_moves_uncollected_skipped_cleans_covers_and_preserves_collected(tmp_path, monkeypatch):
    import sqlite3
    from app.db import get_conn, init_db

    covers_dir = tmp_path / "covers"
    covers_dir.mkdir()
    monkeypatch.setenv("GAME_TRACKER_COVERS_DIR", str(covers_dir))
    orphan_cover = covers_dir / "deadbeefdeadbeef.jpg"
    kept_cover = covers_dir / "1111222233334444.jpg"
    orphan_cover.write_bytes(b"\xff\xd8\xff\xe0test")
    kept_cover.write_bytes(b"\xff\xd8\xff\xe0kept")

    db_file = tmp_path / "v3.db"
    raw = sqlite3.connect(str(db_file))
    raw.executescript(
        """
        CREATE TABLE games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            normalized_title TEXT NOT NULL,
            edition_key TEXT NOT NULL DEFAULT '',
            platform TEXT,
            release_date TEXT,
            genre_tags TEXT,
            source_batch TEXT,
            status TEXT CHECK (status IN ('inbox', 'playing', 'to_play', 'played', 'skipped') OR status IS NULL),
            played INTEGER NOT NULL DEFAULT 0,
            date_played TEXT,
            date_skipped TEXT,
            notes TEXT,
            link TEXT,
            play_status TEXT,
            cover_url TEXT,
            external_source TEXT,
            external_id TEXT,
            created_at TEXT NOT NULL DEFAULT '2026-12-20T00:00:00Z',
            updated_at TEXT NOT NULL DEFAULT '2026-12-21T00:00:00Z',
            UNIQUE (normalized_title, edition_key)
        );
        CREATE TABLE collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            display_mode TEXT NOT NULL DEFAULT 'table',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '2026-12-20T00:00:00Z'
        );
        CREATE TABLE game_collections (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            position INTEGER,
            added_at TEXT NOT NULL DEFAULT '2026-12-20T00:00:00Z',
            PRIMARY KEY (game_id, collection_id)
        );
        INSERT INTO collections (id, slug, name) VALUES (1, 'archive-set', 'Archive Set');
        INSERT INTO games (id, title, normalized_title, status, date_skipped, cover_url, external_source, external_id)
            VALUES (1, 'Unwanted Shovelware', 'unwanted shovelware', 'skipped', '2026-12-22', '/covers/deadbeefdeadbeef.jpg', 'igdb', '999');
        INSERT INTO games (id, title, normalized_title, status, date_skipped, cover_url)
            VALUES (2, 'Collected But Skipped', 'collected but skipped', 'skipped', '2026-12-23', '/covers/1111222233334444.jpg');
        INSERT INTO game_collections (game_id, collection_id) VALUES (2, 1);
        INSERT INTO games (id, title, normalized_title, status) VALUES (3, 'Active Game', 'active game', 'to_play');
        PRAGMA user_version = 3;
        """
    )
    raw.commit()
    raw.close()

    init_db(db_file)

    with get_conn(db_file) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        game_cols = {r["name"] for r in conn.execute("PRAGMA table_info(games)").fetchall()}
        assert "date_skipped" not in game_cols

        games = {r["title"]: r["status"] for r in conn.execute("SELECT title, status FROM games").fetchall()}
        assert games == {"Collected But Skipped": None, "Active Game": "to_play"}

        ignored = conn.execute("SELECT * FROM ignored_games").fetchall()
        assert len(ignored) == 1
        assert ignored[0]["title"] == "Unwanted Shovelware"
        assert ignored[0]["date_skipped"] == "2026-12-22"
        assert ignored[0]["external_id"] == "999"

        for tbl in ("scans", "scan_runs"):
            assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()

    assert not orphan_cover.exists()
    assert kept_cover.exists()


def test_db_path_resolution_and_empty_first_boot(tmp_path, monkeypatch):
    from app.db import DEFAULT_SEED_PATH, get_db_path, resolve_default_db_path

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.delenv("GAME_TRACKER_DB", raising=False)
    monkeypatch.delenv("GAME_TRACKER_SEED_ON_EMPTY", raising=False)

    assert resolve_default_db_path(data_dir) == data_dir / "games.db"
    legacy_db = data_dir / "nintendo_games.db"
    legacy_db.touch()
    assert resolve_default_db_path(data_dir) == legacy_db
    modern_db = data_dir / "games.db"
    modern_db.touch()
    assert resolve_default_db_path(data_dir) == modern_db

    fresh_db = tmp_path / "fresh_boot.db"
    monkeypatch.setenv("GAME_TRACKER_DB", str(fresh_db))
    with TestClient(app) as fresh_client:
        stats = fresh_client.get("/api/stats").json()
        assert stats["total_games"] == 0
        assert stats["skipped"] == 0
        assert stats["collections"] == []

    demo_db = tmp_path / "demo_boot.db"
    monkeypatch.setenv("GAME_TRACKER_DB", str(demo_db))
    monkeypatch.setenv("GAME_TRACKER_SEED_ON_EMPTY", str(DEFAULT_SEED_PATH))
    with TestClient(app) as demo_client:
        demo_stats = demo_client.get("/api/stats").json()
        assert demo_stats["total_games"] >= 8
        assert demo_stats["skipped"] >= 1
```

- [ ] **Step 2: Run pytest on the new v4 schema & DB path tests to verify they fail**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_api.py -k "v3_to_v4 or db_path_resolution or seed_counts" -v`
Expected: FAIL (`SCHEMA_VERSION` still 3, `resolve_default_db_path` missing, `ignored_games` missing).

- [ ] **Step 3: Implement Schema v4 DDL & migration in `app/db.py`, remove `date_skipped` from `games` CRUD/models, generalize `app/seed.py`, and disable unconditional auto-seeding in `app/main.py`**

1. In `app/db.py`:
   - Set `SCHEMA_VERSION = 4`, `VALID_STATUSES = {"inbox", "playing", "to_play", "played"}`, `DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "games.db"`, `LEGACY_DB_PATH = PROJECT_ROOT / "data" / "nintendo_games.db"`, `DEFAULT_SEED_PATH = PROJECT_ROOT / "examples" / "sample_library.json"`.
   - Update `SCHEMA_SQL` so `games` removes `'skipped'` and `date_skipped`, and add `ignored_games`, `scans`, and `scan_runs` DDL + indexes matching release spec §5.3 and scan spec §5.1.
   - Implement `_migrate_games_table_v4(conn)` (handling v1, v2, and v3 DBs: copy uncollected `status = 'skipped'` rows to `ignored_games`, rebuild `games` outside transaction with `PRAGMA foreign_keys = OFF`, convert collection-linked `skipped` rows to `status = NULL` and `played = 1` rows to `status = 'played'`, verify `PRAGMA foreign_key_check`, and delete unreferenced local cover files from migrated skipped rows).
   - Update `_row_to_game_dict` (remove `date_skipped`) and `compute_stats` (`skipped = SELECT COUNT(*) FROM ignored_games`).
   - Implement `resolve_default_db_path` and `get_db_path`.
2. In `app/models.py`, `app/main.py` (`api_create_game`, `api_update_game`), and `app/importer.py`: remove `date_skipped` from `games` SQL `INSERT`/`UPDATE` statements and remove `"skipped"` from `GameStatus` (`Literal["inbox", "playing", "to_play", "played"]`).
3. In `app/seed.py`: route `tabs.skipped` and flat `ignored_games` entries into `ignored_games` (`INSERT OR IGNORE`, skipping titles already in `games`), generalize collection tabs in `tabs`, support flat `{"collections": [...], "games": [...], "ignored_games": [...]}`, and add `--file` / `--db` CLI flags.
4. In `app/main.py` `lifespan`: seed only when `games` count is `0` **and** `GAME_TRACKER_SEED_ON_EMPTY` points to an existing file.

- [ ] **Step 4: Run `tests/test_api.py` to verify existing + new v4 migration/seed tests pass**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_api.py tests/test_config.py tests/test_repo_hygiene.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/db.py app/models.py app/main.py app/importer.py app/seed.py examples/sample_library.json tests/fixtures/seed_fixture.json tests/test_api.py
git commit -m "feat: upgrade to schema v4 with ignored_games table, legacy DB fallback, and clean sample seeder"
```

---

### Task 4: Lightweight `ignored_games` Blocklist API, Backup Round-Trip & Compact `Skipped` UI

**Files:**
- Modify: `app/models.py`
- Modify: `app/importer.py`
- Modify: `app/metadata.py:440-480`
- Modify: `app/main.py`
- Modify: `static/index.html:165-174, 250-286`
- Modify: `static/app.js`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `ignored_games` table from Task 3, `delete_unused_cover_file`, `backfill_manager.enqueue_background_fetch`
- Produces:
  - `POST /api/games/{game_id}/skip` → `{"ignored": dict, "deleted_game_id": int}`
  - `GET /api/ignored?q=<optional>` → `list[dict]`
  - `POST /api/ignored` (`IgnoredCreate`) → `dict` (`201`, or `409` if in `games` or `ignored_games`)
  - `POST /api/ignored/{ignored_id}/restore` (`IgnoredRestore(status="inbox")`) → new game `dict`
  - `DELETE /api/ignored/{ignored_id}` → `{"deleted": True, "id": int, "title": str}`
  - `import_games(..., preserve_row_status: bool = False)` deduplicating against `games` + `ignored_games` by `(normalized_title, edition_key)` and non-empty `(external_source, external_id)`, routing explicit `"status": "skipped"` rows to `ignored_games`, and parsing `{"slug", "name"}` collection dicts.
  - Full v4 backup `GET /api/export` (`schema_version: 4`, including `ignored_games`) ↔ `POST /api/import` round-trip.

- [ ] **Step 1: Write failing tests in `tests/test_api.py` for `/api/games/{id}/skip`, `/api/ignored*`, manual-add auto-unignore, `external_id` import dedupe, and full backup round-trip**

```python
def test_skip_moves_game_to_ignored_cleans_cover_restores_and_forgets(client: TestClient, tmp_path, monkeypatch):
    covers_dir = tmp_path / "covers_skip"
    covers_dir.mkdir()
    monkeypatch.setenv("GAME_TRACKER_COVERS_DIR", str(covers_dir))
    cover_file = covers_dir / "abcdef0123456789.jpg"
    cover_file.write_bytes(b"\xff\xd8\xff\xe0cover")

    created = client.post(
        "/api/games",
        json={
            "title": "Shovelware Racer",
            "platform": "Switch",
            "status": "inbox",
            "cover_url": "/covers/abcdef0123456789.jpg",
            "external_source": "igdb",
            "external_id": "4242",
        },
    ).json()
    before_total = client.get("/api/stats").json()["total_games"]

    # Skip deletes from games, deletes unused cover file, and adds to ignored_games
    skip_res = client.post(f"/api/games/{created['id']}/skip")
    assert skip_res.status_code == 200
    ignored_row = skip_res.json()["ignored"]
    assert ignored_row["title"] == "Shovelware Racer"
    assert not cover_file.exists()

    after_stats = client.get("/api/stats").json()
    assert after_stats["total_games"] == before_total - 1
    assert client.get(f"/api/games/{created['id']}").status_code == 404 or all(
        g["id"] != created["id"] for g in client.get("/api/games").json()
    )

    # Routine import deduplicates against ignored_games by title AND by (external_source, external_id)
    imp = client.post(
        "/api/import",
        json={
            "target_status": "inbox",
            "games": [
                {"title": "  shovelware   racer "},
                {"title": "Shovelware Racer: Renamed Subtitle", "external_source": "igdb", "external_id": "4242"},
            ],
        },
    ).json()
    assert imp["inserted"] == 0
    assert imp["skipped_duplicates"] == 2

    # Restore moves it back into games
    restored = client.post(f"/api/ignored/{ignored_row['id']}/restore", json={"status": "to_play"})
    assert restored.status_code == 200
    assert restored.json()["status"] == "to_play"
    assert all(i["id"] != ignored_row["id"] for i in client.get("/api/ignored").json())

    # Skip again, then manually POST /api/games auto-removes from ignored_games
    skip2 = client.post(f"/api/games/{restored.json()['id']}/skip").json()["ignored"]
    manual = client.post("/api/games", json={"title": "Shovelware Racer", "status": "playing"})
    assert manual.status_code == 201
    assert all(i["id"] != skip2["id"] for i in client.get("/api/ignored").json())


def test_v4_export_and_import_backup_roundtrip_preserves_statuses_collections_and_ignored(client: TestClient, tmp_path, monkeypatch):
    # Create a played game and a collection with grid display_mode
    col = client.post("/api/collections", json={"name": " Sci-Fi Picks ", "description": "Space games", "display_mode": "grid"}).json()
    client.post(
        "/api/games",
        json={"title": "Outer Wilds", "platform": "PC", "status": "played", "played": True, "date_played": "2026-11-10", "collections": [col["slug"]]},
    )
    backup = client.get("/api/export").json()
    assert backup["schema_version"] == 4
    assert len(backup["ignored_games"]) >= 2

    # Import backup into a brand-new empty DB via POST /api/import (no ?target_status override)
    restore_db = tmp_path / "restored.db"
    monkeypatch.setenv("GAME_TRACKER_DB", str(restore_db))
    with TestClient(app) as fresh:
        res = fresh.post("/api/import", json=backup)
        assert res.status_code == 200
        body = res.json()
        assert body["inserted"] == backup["counts"]["total_games"]
        assert body["ignored_inserted"] == len(backup["ignored_games"])

        restored_stats = fresh.get("/api/stats").json()
        assert restored_stats["total_games"] == backup["counts"]["total_games"]
        assert restored_stats["played"] == 1
        assert restored_stats["skipped"] == len(backup["ignored_games"])
        scifi = next(c for c in restored_stats["collections"] if c["slug"] == col["slug"])
        assert scifi["display_mode"] == "grid"
        assert scifi["description"] == "Space games"
```

- [ ] **Step 2: Run the new `ignored_games` and backup round-trip tests to verify they fail**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_api.py -k "skip_moves_game_to_ignored or v4_export_and_import_backup_roundtrip" -v`
Expected: FAIL (`404` on `/api/games/{id}/skip` and `/api/ignored`).

- [ ] **Step 3: Implement `/api/games/{id}/skip`, `/api/ignored*`, `import_games` `ignored_games` + `external_id` dedupe, backup round-trip, `_attach_existing_games`, and the compact `Skipped` UI**

1. `app/models.py`: add `IgnoredCreate`, `IgnoredRestore`, and `ignored_inserted: int = 0` + `scans_inserted: int = 0` on `ImportResult`.
2. `app/importer.py`:
   - In `_parse_collections_field`: accept `dict` items (`item.get("slug") or item.get("name")`) as well as strings.
   - In `import_games`: add `preserve_row_status: bool = False`. Before inserting, check `games` (by `(normalized_title, edition_key)` or non-empty `(external_source, external_id)`) and `ignored_games` (by `(normalized_title, edition_key)` or non-empty `(external_source, external_id)`). Route rows with `raw.get("status") == "skipped"` into `ignored_games` (`INSERT OR IGNORE`, incrementing `ignored_inserted`). When `preserve_row_status=True` and `"status"` is in `raw`, honor per-row `status` (`None` or valid status) and `played` / `date_played` sync rules.
3. `app/metadata.py`: in `_attach_existing_games`, check `ignored_games` for any candidate not in `games` and annotate `existing_game = {"id": None, "ignored_id": r["id"], "title": r["title"], "status": "skipped"}`.
4. `app/main.py`:
   - Implement `POST /api/games/{game_id}/skip`, `GET /api/ignored`, `POST /api/ignored`, `POST /api/ignored/{ignored_id}/restore`, and `DELETE /api/ignored/{ignored_id}`.
   - In `POST /api/games` and `PATCH /api/games/{game_id}`, delete any matching `(normalized_title, edition_key)` or non-empty `(external_source, external_id)` row from `ignored_games`.
   - Update `GET /api/export` (`schema_version: 4`, `"ignored_games": [...]`) and `POST /api/import` (detect backup objects where `"exported_at"` is in `body` and `"target_status"` is neither in `body` nor passed as `?target_status=`: upsert top-level `"collections"` with `description`/`display_mode`/`sort_order`, call `import_games(..., preserve_row_status=True)`, and `INSERT OR IGNORE` top-level `"ignored_games"`).
5. `static/index.html` & `static/app.js`:
   - Remove `<option value="skipped">Skipped</option>` from `#filter-status` and `#game-status`, and remove `#game-date-skipped-wrap`.
   - Change row **Skip** actions in `Inbox`, `Currently Playing`, and `To Play` to `POST /api/games/${game.id}/skip`.
   - When `state.view === "skipped"`, fetch `/api/ignored` (with `?q=`), hide game-only toolbar filters (`Platform`, `Status`, `Played`, `Table/Grid` toggle), and render a 3-column table (**Title**, **Date Skipped**, **Actions**: `→ Inbox`, `→ To Play`, `Forget`).
   - In `sendJsonImport` (`static/app.js`), omit `?target_status=` when importing a JSON object containing `"exported_at"` and no `"target_status"`.

- [ ] **Step 4: Run `node --check static/app.js` and full `pytest`**

Run: `node --check static/app.js && uv run --offline --with httpx --with pytest python -m pytest -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/models.py app/importer.py app/metadata.py app/main.py static/index.html static/app.js tests/test_api.py
git commit -m "feat: replace skipped game rows with lightweight ignored_games blocklist and v4 backup restore"
```

---

### Task 5: Multi-Platform Expansion, Branding & Scan-Ready IGDB Client (Rate Limiter, 429 Retry & `game_type`)

**Files:**
- Modify: `app/db.py`
- Modify: `app/covers.py`
- Modify: `app/metadata.py`
- Modify: `app/main.py`
- Modify: `app/__init__.py`
- Modify: `static/index.html`
- Modify: `static/styles.css`
- Modify: `static/app.js`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `app.db.get_conn`, `app.covers.http_request`
- Produces:
  - Expanded `app.db.CANONICAL_PLATFORMS` (34 entries ending in `"Other"`) and custom DB platform merging in `compute_stats(conn)["platforms"]`.
  - Expanded `app.covers.PLATFORM_TO_IGDB_IDS`, `ALL_KNOWN_IGDB_IDS`, and `get_user_agent() -> str`.
  - `_IGDBRateLimiter(min_interval: float = 1.0 / 3.0, clock=time.monotonic, sleeper=time.sleep)` and `IGDBClient.query_endpoint(self, endpoint: str, body_str: str) -> list[dict[str, Any]]` with HTTP 429 backoff `(1.0, 2.0, 4.0)` and `game_type` replacing `category`.
  - Multi-platform `app.metadata.map_igdb_platforms(platform_ids: set[int], preferred_platform: str | None = None) -> str | None` and `_STORE_AND_PLATFORM_HOSTS`.

- [ ] **Step 1: Write failing tests in `tests/test_api.py` for custom DB platforms, multi-platform IGDB mapping, IGDB rate limiter + 429 retry + `game_type`, weekly-scan JSON import contract, and Simple Game Tracker branding**

```python
def test_custom_imported_platforms_appear_in_stats_before_other(client: TestClient):
    assert client.post("/api/games", json={"title": "Metal Slug", "platform": "Neo Geo", "status": "to_play"}).status_code == 201
    platforms = client.get("/api/stats").json()["platforms"]
    for expected in ("PC", "PS5", "Xbox Series X|S", "Steam Deck", "Switch 2", "Neo Geo"):
        assert expected in platforms
    assert platforms[-1] == "Other"
    assert platforms.index("Neo Geo") < platforms.index("Other")


def test_multiplatform_igdb_mapping_and_store_links():
    from app.metadata import extract_igdb_release_date, map_igdb_platforms, select_igdb_link

    assert map_igdb_platforms({6}) == "PC"
    assert map_igdb_platforms({167}) == "PS5"
    assert map_igdb_platforms({169}) == "Xbox Series X|S"
    assert map_igdb_platforms({6, 167, 130}, preferred_platform="PS5") == "PS5"
    assert map_igdb_platforms({6, 3}, preferred_platform="Steam Deck") == "Steam Deck"
    assert map_igdb_platforms({130, 508, 6}) == "Switch / Switch 2"

    row = {
        "first_release_date": 1600000000,
        "release_dates": [{"platform": 6, "date": 1600000000}, {"platform": 167, "date": 1704067200}],
        "websites": [{"url": "https://x.com/example"}, {"url": "https://store.steampowered.com/app/10/Example/"}],
    }
    assert extract_igdb_release_date(row, "PS5") == "2024-01-01"
    assert select_igdb_link(row) == "https://store.steampowered.com/app/10/Example/"


def test_igdb_rate_limiter_429_retry_and_game_type_query(monkeypatch):
    import json
    from app import covers

    fake_now = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return fake_now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(round(dt, 4))
        fake_now[0] += dt

    limiter = covers._IGDBRateLimiter(min_interval=1.0 / 3.0, clock=fake_clock, sleeper=fake_sleep)
    monkeypatch.setattr(covers, "_igdb_rate_limiter", limiter)

    calls: list[tuple[str, str]] = []
    responses = [
        (200, "application/json", json.dumps({"access_token": "tok", "expires_in": 3600}).encode()),
        (429, "application/json", b'{"message":"Too Many Requests"}'),
        (429, "application/json", b'{"message":"Too Many Requests"}'),
        (200, "application/json", json.dumps([{"id": 1, "name": "Celeste", "game_type": 0, "platforms": [{"id": 6}], "cover": {"image_id": "co1"}}]).encode()),
        (200, "application/json", json.dumps([{"id": 2, "name": "Action"}]).encode()),
    ]

    def fake_http(url, *, method="GET", headers=None, data=None, **kwargs):
        calls.append((url, (data or b"").decode("utf-8", errors="ignore")))
        return responses.pop(0)

    monkeypatch.setattr(covers, "http_request", fake_http)
    client = covers.IGDBClient(client_id="cid", client_secret="sec")
    results = client.search("Celeste", platform="PC")
    genres = client.query_endpoint("genres", "fields id,name; limit 10;")

    assert len(results) == 1
    assert genres == [{"id": 2, "name": "Action"}]
    assert "game_type" in calls[1][1] and "category" not in calls[1][1]
    assert calls[-1][0] == "https://api.igdb.com/v4/genres"
    # Two 429 backoffs (1.0s, 2.0s) + rate-limiter spacing when immediate back-to-back call occurs
    assert 1.0 in sleeps and 2.0 in sleeps
    assert any(0.3 <= s <= 0.34 for s in sleeps)


def test_weekly_scan_json_contract_and_simple_game_tracker_branding(client: TestClient):
    from app.covers import get_user_agent

    payload = {
        "schema_version": "1.0",
        "batch_name": "Weekly Release Scan – December 28, 2026",
        "source_batch": "Weekly Release Scan – December 28, 2026",
        "target_status": "inbox",
        "target_collection": None,
        "generated_at": "2026-12-28T08:54:31-06:00",
        "sources": ["IGDB (https://www.igdb.com)"],
        "games": [
            {"title": "Forspoken", "platform": "PS5", "release_date": None, "edition_key": ""},  # in ignored_games
            {"title": "Metroid Prime 4", "platform": "Switch 2", "release_date": "2027-03-15", "edition_key": ""},
        ],
    }
    res = client.post("/api/import", json=payload).json()
    assert res["inserted"] == 1
    assert res["skipped_duplicates"] == 1
    assert "Forspoken" in res["duplicate_titles"]

    html = client.get("/").text
    assert "<title>Simple Game Tracker</title>" in html
    assert "Nintendo Library" not in html
    assert 'filename="simple-game-tracker-backup-' in client.get("/api/export").headers["content-disposition"]
    assert "SimpleGameTracker/1.0" in get_user_agent()
```

- [ ] **Step 2: Run the new Task 5 tests to verify they fail**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_api.py -k "custom_imported_platforms or multiplatform_igdb or igdb_rate_limiter or weekly_scan_json_contract" -v`
Expected: FAIL

- [ ] **Step 3: Implement multi-platform expansion, `IGDBClient.query_endpoint` + rate limiter + 429 retry + `game_type`, and Simple Game Tracker branding**

1. `app/db.py`: expand `CANONICAL_PLATFORMS` per release spec §5.4 and merge distinct non-empty custom `games.platform` values (case-deduplicated, sorted case-insensitively) immediately before `"Other"` in `compute_stats(conn)`.
2. `app/covers.py`:
   - Expand `PLATFORM_TO_IGDB_IDS` and define `ALL_KNOWN_IGDB_IDS = set().union(*PLATFORM_TO_IGDB_IDS.values())` (keep `ALL_NINTENDO_IGDB_IDS = ALL_KNOWN_IGDB_IDS` alias if needed internally; score against `ALL_KNOWN_IGDB_IDS`).
   - Add `get_user_agent() -> str` honoring `GAME_TRACKER_USER_AGENT` / `GAME_TRACKER_REPO_URL`, defaulting to `"SimpleGameTracker/1.0 (local game library)"`, and use it in `http_request`.
   - Implement thread-safe `_IGDBRateLimiter(min_interval=1.0/3.0, clock=time.monotonic, sleeper=time.sleep)` and module singleton `_igdb_rate_limiter`.
   - Implement `IGDBClient.query_endpoint(self, endpoint: str, body_str: str) -> list[dict[str, Any]]` posting to `f"https://api.igdb.com/v4/{endpoint.strip('/')}"` through `_igdb_rate_limiter.wait()`, retrying HTTP `429` up to 3 times with backoff `(1.0, 2.0, 4.0)` via `_igdb_rate_limiter.sleeper`, then raising `RuntimeError`. Keep `query_games` as `return self.query_endpoint("games", body_str)`.
   - Replace `category` with `game_type` in `_query_raw`, reading `row.get("game_type", row.get("category"))`.
3. `app/metadata.py`: update `PLATFORM_PRIORITY`, `map_igdb_platforms`, `_STORE_AND_PLATFORM_HOSTS` per release spec §5.4, and replace `category` with `game_type` in `search_igdb_metadata`.
4. Rebrand `app/main.py` (`title="Simple Game Tracker"`, export filename `simple-game-tracker-backup-{today_iso()}.json`), `app/__init__.py`, `static/index.html` (`Simple Game Tracker` / `Game Library`, neutral placeholders without Nintendo/GameFly references), `static/styles.css`, and `static/app.js`.

- [ ] **Step 4: Run `node --check static/app.js` and full `pytest`**

Run: `node --check static/app.js && uv run --offline --with httpx --with pytest python -m pytest -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/ static/ tests/test_api.py
git commit -m "feat: expand multi-platform IGDB support, add shared rate limiter, and rebrand to Simple Game Tracker"
```

---

### Task 6: Configurable IGDB Release Scan Engine, Scheduler & CLI (`app/scan.py` & REST Endpoints)

**Files:**
- Create: `app/scan.py`
- Modify: `app/models.py`
- Modify: `app/main.py`
- Test: `tests/test_scan.py`

**Interfaces:**
- Consumes: `IGDBClient.query_endpoint`, `PLATFORM_TO_IGDB_IDS`, `map_igdb_platforms`, `extract_igdb_genre_tags`, `select_igdb_link`, `trim_summary`, `import_games`, `download_and_cache_cover` / `_apply_cover_record`, `scans` & `scan_runs` tables.
- Produces:
  - `app.models`: `ScanWindow`, `ScanFilters`, `ScanCreate`, `ScanUpdate`, `ScanPreviewRequest`
  - `app.scan`: `fetch_scan_options`, `matches`, `map_igdb_game_to_import_row`, `preview_scan`, `run_scan`, `export_scan_payload`, `run_due_scans`, `ScanScheduler`, and `python -m app.scan` (`--list`, `--scan`, `--due`, `--dry-run`, `--export`, `--db`).
  - REST routes in `app/main.py`: `GET /api/scan-options`, `GET /api/scans`, `POST /api/scans`, `PATCH /api/scans/{scan_id}`, `DELETE /api/scans/{scan_id}`, `POST /api/scans/preview`, `POST /api/scans/{scan_id}/preview`, `POST /api/scans/{scan_id}/run`, `GET /api/scans/{scan_id}/runs`, `GET /api/scans/{scan_id}/export`, `scans_enabled: bool` in `/api/stats`, and `"scans"` round-trip in `GET /api/export` ↔ `POST /api/import`.

- [ ] **Step 1: Write failing unit, API, scheduler, backup round-trip, and CLI tests in `tests/test_scan.py`**

Cover all spec §5.11 and Review Focus #2–#4 scenarios using a fake `IGDBClient`:
1. `test_matches_enforces_single_release_date_platform_window_region_and_all_filters`:
   - Multi-valued `release_dates` false-positive trap: game has `{platform: 6 (PC), date: 2024-01-01}` and `{platform: 167 (PS5), date: 2027-02-10}`; scan for `platform_ids=[130]` or `platform_ids=[6]` with `[2026-12-29, +90d]` returns `None`, while `platform_ids=[167]` matches.
   - Region filter (`release_region_ids=[2]`), `newly_added_days=7` with `release_dates=[]`, `genre_ids_any` / `genre_ids_none`, `theme_ids_any` / `theme_ids_none`, `game_mode_ids_any`, `min_hypes`, and case-insensitive `title_exclude`.
2. `test_mapping_date_formats_switch_collapse_and_unknown_platform`:
   - Exact day (`date_format=0`) → `"2027-02-14"`; month-only (`date_format=1` or `human="Feb 2027"`) → `"2027"` + `"release window: Feb 2027"` in `notes`; year (`date_format=2`) → `"2027"`; quarter (`date_format=3` or `4`, `human="Q2 2027"`) → `"2027"` + `"release window: Q2 2027"` in `notes`; TBD (`date_format=7` or `human="TBD"`) → `"TBD"`; newly-added dateless → `None`.
   - Qualifying releases on both `130` and `508` map to `"Switch / Switch 2"`; unknown platform ID `999` with `platforms=[{"id": 999, "name": "Playdate"}]` maps to `"Playdate"`.
3. `test_scan_crud_preview_run_dedupe_against_ignored_and_collection_deletion`:
   - Unconfigured IGDB returns `409` on `/api/scan-options`, `/api/scans/preview`, `/api/scans/{id}/run`, and `scans_enabled == False` in `/api/stats`.
   - Preview classifies `new`, `duplicate` in `games` (with status), and `duplicate` in `ignored_games` (`status == "skipped"`, `date_skipped`), writing 0 rows and 0 `scan_runs`.
   - `POST /api/scans/{id}/run` inserts new rows with `external_source="igdb"`, skips `ignored_games` and `external_id`-renamed titles, records `scan_runs` (`status="ok"`), updates `last_run_at`, and re-running inserts `0`.
   - Deleting the scan's target collection sets `target_collection_id = NULL` and the scan still runs cleanly.
4. `test_scan_mid_pagination_error_imports_nothing_and_concurrent_due_claim_runs_once`:
   - Page 1 returns 500 rows, Page 2 raises `RuntimeError("IGDB HTTP 500")` → 0 games inserted, `scan_runs` records `status="error"`, and `last_run_at` is restored to its prior value.
   - Two `run_due_scans()` calls against the same due timestamp execute the IGDB query and run once via atomic `UPDATE scans SET last_run_at = ... WHERE id = ? AND ...`.
5. `test_scan_cli_and_export_roundtrip`:
   - `python -m app.scan --list`, `--dry-run --export out.json` produces weekly-scan-contract JSON accepted by `POST /api/import`, and `GET /api/export` → `POST /api/import` restores saved `scans` onto a fresh DB.

- [ ] **Step 2: Run `tests/test_scan.py` to verify it fails**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_scan.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.scan'`

- [ ] **Step 3: Implement `ScanFilters` models in `app/models.py`, `app/scan.py`, and scan REST + backup routes in `app/main.py`**

1. `app/models.py`: add `ScanWindow`, `ScanFilters`, `ScanCreate`, `ScanUpdate`, `ScanPreviewRequest` matching scan spec §5.2 & §5.9.
2. `app/scan.py`:
   - `fetch_scan_options`: query IGDB `platforms`, `game_types`, `genres`, `themes`, `game_modes`, `release_date_regions` (`limit 500;`), annotate platforms with `known = id in ALL_KNOWN_IGDB_IDS`, cache in process memory for 24h.
   - `matches(game, filters, today)`: authoritative Python evaluation ensuring at least one `release_dates` entry satisfies `platform_ids`, `window`, and `release_region_ids` simultaneously (or `newly_added_days` matches `created_at` + `platforms`), plus type/genre/theme/mode/hype/title filters, returning `MatchResult` and stage drop counters.
   - Paginate `/games` (`sort id asc; limit 500; offset k`) in memory before calling `import_games` so mid-run errors never commit partial imports; trim `scan_runs` to the newest 50 per scan; queue CDN cover downloads (`t_cover_big/<image_id>.jpg`) for newly inserted games when `fetch_covers` is true without extra IGDB API queries.
   - Implement atomic due claiming in `run_due_scans`, `ScanScheduler` daemon thread (30s initial delay, 3600s interval, skipped when `GAME_TRACKER_DISABLE_SCHEDULED_SCANS == "1"`), and `argparse` CLI (`--list`, `--scan`, `--due`, `--dry-run`, `--export`, `--db`, exit codes `0`/`1`/`2`).
3. `app/main.py` & `app/db.py`: wire `/api/scan-options`, `/api/scans*`, `scans_enabled` in `compute_stats`, `ScanScheduler` in `lifespan`, and `"scans"` serialization/restoration in `GET /api/export` & `POST /api/import`.

- [ ] **Step 4: Run full `pytest` suite**

Run: `uv run --offline --with httpx --with pytest python -m pytest -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/models.py app/scan.py app/db.py app/main.py tests/test_scan.py
git commit -m "feat: add configurable IGDB release scan engine, scheduler, CLI, and API"
```

---

### Task 7: Scans Filter Builder & Preview `<dialog>` UI (`static/index.html`, `static/app.js`, `static/styles.css`)

**Files:**
- Modify: `static/index.html`
- Modify: `static/styles.css`
- Modify: `static/app.js`
- Test: `tests/test_scan.py`

**Interfaces:**
- Consumes: `/api/stats` (`scans_enabled`), `/api/scan-options`, `/api/scans`, `/api/scans/preview`, `/api/scans/{id}/preview`, `/api/scans/{id}/run`, `/api/scans/{id}/runs`, `/api/scans/{id}/export` from Task 6.
- Produces: Topbar `#btn-open-scans` button and native `<dialog id="scans-dialog" class="modal modal-lg" closedby="any" aria-labelledby="scans-dialog-title">` with Scans List view, Filter Builder Editor view (tri-state genre/theme chips, searchable platform checkboxes with tracker-known platforms first, window + newly-added toggle, live dry-run Preview table with stage counts, Save / Save & Run), Run History drawer, and unconfigured-IGDB setup banner.

- [ ] **Step 1: Write failing UI structure and JS syntax tests in `tests/test_scan.py`**

```python
def test_scans_dialog_html_structure_and_accessibility_attributes(client: TestClient):
    html = client.get("/").text
    assert 'id="btn-open-scans"' in html
    assert 'id="scans-dialog"' in html
    assert 'closedby="any"' in html
    assert 'aria-labelledby="scans-dialog-title"' in html
    assert 'id="scan-editor-form"' in html
    assert 'id="btn-preview-scan"' in html
    assert 'id="scan-preview-results"' in html
```

- [ ] **Step 2: Run the UI test to verify it fails**

Run: `uv run --offline --with httpx --with pytest python -m pytest tests/test_scan.py -k "scans_dialog_html_structure" -v`
Expected: FAIL

- [ ] **Step 3: Implement `#btn-open-scans` and `#scans-dialog` in `static/index.html`, `static/styles.css`, and `static/app.js`**

- Follow `AGENTS.md` §4 strictly: native `<dialog closedby="any" aria-labelledby="scans-dialog-title">` opened with `showModal()`, `overscroll-behavior: contain`, light-dismiss backdrop fallback, zero `role="dialog"` / `aria-modal`, `light-dark()` + `prefers-color-scheme: dark` tokens, and 100% `textContent` / DOM element builders (validate external URLs start with `http://` or `https://`).
- When `state.stats.scans_enabled` is `false`, render clear `.env` (`IGDB_CLIENT_ID` / `IGDB_CLIENT_SECRET`) setup instructions inside `#scans-dialog` without firing `/api/scan-options`.
- Support saved scan list (Enabled toggle, Run, Preview, Export JSON, History, Edit, Delete) and editor form (Name, searchable Platforms with known platforms first + collapsible "All IGDB platforms", Window `past_days`/`future_days` + `newly_added_days`, Regions/Types/Modes checkboxes, tri-state Any/Include/Exclude chips for Genres & Themes, `min_hypes`, `title_exclude` textarea, Target Status/Collection/`tag_existing`/`fetch_covers`, Schedule Manual/Daily/Weekly/Every N days, and inline **Preview** before saving showing stage drop counts and grouped `Would add` / `Already in library` / `Already skipped` / `Invalid` rows).

- [ ] **Step 4: Run `node --check static/app.js` and full `pytest`**

Run: `node --check static/app.js && uv run --offline --with httpx --with pytest python -m pytest -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add static/index.html static/styles.css static/app.js tests/test_scan.py
git commit -m "feat: add IGDB release scans filter builder and dry-run preview dialog"
```

---

### Task 8: Cross-Platform Launchers, Packaging, Docker, CI & Public Documentation

**Files:**
- Modify: `start`
- Move/Modify: `Start Game Tracker.command` → `Start Simple Game Tracker.command`
- Create: `start.bat`
- Modify: `pyproject.toml`
- Modify: `requirements.txt`
- Create: `LICENSE`
- Create: `Dockerfile`
- Create: `compose.yaml`
- Create: `.github/workflows/ci.yml`
- Modify: `README.md`
- Modify: `AGENTS.md`
- Test: `tests/test_launchers.py`

**Interfaces:**
- Consumes: `app.config`, `app.scan`, `examples/sample_library.json`, `GAME_TRACKER_SEED_ON_EMPTY`
- Produces: Portable `./start [--no-open] [--dev] [--demo] [--help]`, `Start Simple Game Tracker.command`, `start.bat`, `MIT` `LICENSE`, `Dockerfile` + `compose.yaml`, `.github/workflows/ci.yml`, and complete public `README.md` + `AGENTS.md`.

- [ ] **Step 1: Write failing launcher & release-packaging tests in `tests/test_launchers.py`**

```python
from __future__ import annotations

import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_launcher_scripts_and_release_files():
    start_script = PROJECT_ROOT / "start"
    mac_cmd = PROJECT_ROOT / "Start Simple Game Tracker.command"
    assert start_script.is_file()
    assert mac_cmd.is_file()
    assert not (PROJECT_ROOT / "Start Game Tracker.command").exists()
    for rel in ("start.bat", "LICENSE", "Dockerfile", "compose.yaml", ".github/workflows/ci.yml"):
        assert (PROJECT_ROOT / rel).is_file(), f"Missing {rel}"

    subprocess.run(["bash", "-n", str(start_script), str(mac_cmd)], check=True)

    help_proc = subprocess.run([str(start_script), "--help"], capture_output=True, text=True, check=False)
    assert help_proc.returncode == 0
    for flag in ("--no-open", "--dev", "--demo"):
        assert flag in help_proc.stdout
```

- [ ] **Step 2: Run `tests/test_launchers.py` to verify it fails**

Run: `uv run --offline --with pytest python -m pytest tests/test_launchers.py -v`
Expected: FAIL

- [ ] **Step 3: Implement portable launchers, `pyproject.toml` / `requirements.txt`, `LICENSE`, `Dockerfile`, `compose.yaml`, CI workflow, `README.md`, and `AGENTS.md`**

1. Rewrite `./start` supporting `--no-open`, `--dev` (`--reload`), `--demo` (`GAME_TRACKER_SEED_ON_EMPTY="$SCRIPT_DIR/examples/sample_library.json"`), and `-h`/`--help`; source `$SCRIPT_DIR/start.local.sh` if present; honor `HOST` (default `127.0.0.1`) and `PORT` (default `8765`); open browser via `open` / `wslview` / `xdg-open` / `python3 -m webbrowser`; resolve runner across `uv` → `$HOME/.local/bin/uv` → `.venv/bin/uvicorn` → `python3 -m uvicorn`.
2. Rename `Start Game Tracker.command` → `Start Simple Game Tracker.command` (`chmod +x`) and create `start.bat`.
3. Update `pyproject.toml` (`name = "simple-game-tracker"`, lower-bounded runtime deps + `[dependency-groups] dev = ["pytest>=8.0", "httpx>=0.27"]`, `[tool.uv] package = false`) and `requirements.txt`; run `uv lock --offline` if needed.
4. Create `LICENSE` (`MIT`, `Copyright (c) 2026 Simple Game Tracker Contributors`), `Dockerfile` (`python:3.12-slim`, `/app/data`, `HOST=0.0.0.0`, `PORT=8765`), `compose.yaml` (`127.0.0.1:8765:8765`, `./data:/app/data`, optional `.env`), and `.github/workflows/ci.yml` (`bash -n start "Start Simple Game Tracker.command"`, `node --check static/app.js`, `pytest -v`).
5. Rewrite `README.md` and update `AGENTS.md` for **Simple Game Tracker** (`SCHEMA_VERSION = 4`), documenting multi-platform library tracking, the lightweight `ignored_games` skip list, optional `.env` IGDB credentials, configurable IGDB Release Scans (UI Filter Builder + `python -m app.scan --due` examples for cron, macOS `launchd`, Windows Task Scheduler, and Docker), JSON/CSV import & full v4 backup export/restore, `--demo` quick start, and `HOST=0.0.0.0` LAN/reverse-proxy guidance.

- [ ] **Step 4: Run full verification checklist and confirm live `data/nintendo_games.db` integrity**

Run:
```bash
node --check static/app.js
bash -n start "Start Simple Game Tracker.command"
uv run --offline --with httpx --with pytest python -m pytest -v
git status --short
```
Expected: All syntax checks and tests (`test_repo_hygiene.py`, `test_config.py`, `test_api.py`, `test_scan.py`, `test_launchers.py`) exit `0`; `data/nintendo_games.db`, `data/covers/`, `data/local-archive/`, and `start.local.sh` remain untouched and untracked by Git.

- [ ] **Step 5: Commit**

```bash
git rm -f "Start Game Tracker.command" 2>/dev/null || true
git add start "Start Simple Game Tracker.command" start.bat pyproject.toml uv.lock requirements.txt LICENSE Dockerfile compose.yaml .github/workflows/ci.yml README.md AGENTS.md tests/test_launchers.py
git commit -m "chore: add cross-platform launchers, Docker, MIT license, CI, and public v1.0 documentation"
```
