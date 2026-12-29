# Simple Game Tracker

A fast, local-first, multi-platform game library tracker built with **Python 3.11+ / FastAPI / SQLite** and zero-build vanilla **HTML5 / CSS3 / ES modules**.

Track games across **PC, Mac, Linux, Steam Deck, Nintendo, PlayStation, Xbox, Sega, mobile, and custom platforms** with a clean table/grid UI, collections, local cover art caching, a lightweight skip/ignore blocklist, JSON/CSV imports, full backups, and optional **configurable IGDB release scans**.

## Screenshots

| Cover Grid (Dark Mode) | Table View (Light Mode) |
| :---: | :---: |
| ![Simple Game Tracker Cover Grid in Dark Mode](docs/screenshots/grid-dark.png) | ![Simple Game Tracker Table View in Light Mode](docs/screenshots/table-light.png) |

---

## Features

- **Minimalist workflow:**
  - **Library:** `Inbox` (triage queue), `Currently Playing`, `To Play`.
  - **Collections:** Orthogonal many-to-many collections (`Favorites`, series lists, yearly lists, etc.) — deleting a collection never deletes your games.
  - **Archive:** `Played`, `Skipped` (lightweight blocklist), and `All Games`.
- **Table & Cover Grid views:** Toggle per view between a sortable responsive table with compact thumbnails and a portrait cover-art grid.
- **Lightweight `Skipped` blocklist (`ignored_games`):** Skipping a game removes it from `games` (and cleans up any unused local cover file) while storing a small tombstone so future imports and IGDB scans never re-add it. Restore to `Inbox`/`To Play` or `Forget` anytime.
- **Multi-platform + custom platforms:** Supports 34 canonical platforms plus any custom platform name imported or discovered via IGDB (merged automatically into filter dropdowns before `Other`).
- **Cover art & metadata lookup:** Works out of the box with **Wikipedia / Open Graph** fallbacks and manual upload/URL. Add optional **IGDB** API credentials for high-quality cover art, metadata auto-fill, and release scans.
- **Configurable IGDB Release Scans (optional):**
  - Build named scans in the **Scans** dialog using live IGDB option lists (platforms, release window, newly-added games, regions, game types, game modes, tri-state include/exclude genres & themes, minimum hype, excluded title words).
  - **Preview (dry run)** before saving — see stage counts, what would be added, what is already in your library, and what is already skipped.
  - Run manually from the UI, automatically on an optional schedule while the server runs, or headlessly via `python -m app.scan` (cron / `launchd` / Task Scheduler / Docker).
  - Never overwrites existing games or re-adds skipped titles.
- **Full JSON / CSV import & v4 backup restore:** Case-insensitive deduplication by title+edition and `(external_source, external_id)` across both `games` and `ignored_games`. Re-importing a `GET /api/export` backup restores per-row statuses, collection metadata, skipped titles, and saved scans.
- **Light / Dark theme:** Follows OS preference with a persistent toggle and zero flash of wrong theme.

---

## Quick Start

### macOS / Linux / WSL

```sh
./start
```

Options:
- `./start --demo` — Seed an empty database with `examples/sample_library.json` (great for trying out the app).
- `./start --dev` — Enable `--reload` for local development.
- `./start --no-open` — Start without automatically opening a browser.
- `./start --help` — Show all flags and environment overrides.

On macOS, you can also double-click **`Start Simple Game Tracker.command`**.

Fresh installations start with an **empty database** at `data/games.db` (if an older `data/nintendo_games.db` already exists, it is automatically detected and used).

### Windows

```bat
start.bat
```

Supports the same `--demo`, `--dev`, `--no-open`, and `--help` flags.

### Docker

```sh
docker compose up -d
```

Data persists in `./data` on the host (`./data:/app/data`), bound to `127.0.0.1:8765` by default.

> **Security note:** Simple Game Tracker is a single-user local/self-hosted app with no built-in authentication. Keep `HOST=127.0.0.1` for local use. If you bind `HOST=0.0.0.0` on a LAN or expose it remotely, put it behind a reverse proxy with authentication and HTTPS.

---

## Optional Configuration (`.env`)

Copy `.env.example` to `.env` (gitignored) to configure optional settings. Real environment variables always take precedence over `.env`.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `IGDB_CLIENT_ID` | *(empty)* | Optional Twitch/IGDB Client ID for covers, metadata, and release scans. |
| `IGDB_CLIENT_SECRET` | *(empty)* | Optional Twitch/IGDB Client Secret. |
| `HOST` | `127.0.0.1` | Server bind address. |
| `PORT` | `8765` | Server port. |
| `GAME_TRACKER_DB` | `data/games.db` | Override SQLite database path (falls back to `data/nintendo_games.db` if present). |
| `GAME_TRACKER_COVERS_DIR` | `data/covers` | Override local cover cache directory. |
| `GAME_TRACKER_REPO_URL` | *(empty)* | Optional repository URL included in outbound `User-Agent` headers. |
| `GAME_TRACKER_SEED_ON_EMPTY` | *(empty)* | Path to a JSON library file used to seed an empty DB on startup (set by `--demo`). |
| `GAME_TRACKER_DISABLE_SCHEDULED_SCANS` | `0` | Set to `1` to disable the in-process hourly scheduled-scan checker. |

If you prefer fetching secrets from a local password manager or CLI tool, place a gitignored **`start.local.sh`** in the repo root — `./start` automatically sources it when present.

---

## Setting Up IGDB (Optional)

1. Create a free app in the [Twitch Developer Console](https://dev.twitch.tv/console/apps) (Category: *Application Integration*, OAuth Redirect URL: `http://localhost`).
2. Copy the **Client ID** and generate a **Client Secret**.
3. Add `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` to `.env` and restart the app.
4. Click **Scans** in the topbar to create and preview your first upcoming-release scan.

All IGDB calls share a process-wide rate limiter (≤ 3 req/s with automatic HTTP `429` backoff retry).

---

## Scheduled Release Scans CLI (`python -m app.scan`)

Scans can run on their configured schedule automatically while the server is running, or headlessly from an OS scheduler:

```sh
python -m app.scan --list
python -m app.scan --due
python -m app.scan --scan "PC & Switch Upcoming" --dry-run
python -m app.scan --scan "PC & Switch Upcoming" --dry-run --export out.json
python -m app.scan --scan "PC & Switch Upcoming"
```

### Scheduler Examples

- **cron (Linux / macOS):**
  ```cron
  0 9 * * * cd /path/to/simple-game-tracker && .venv/bin/python -m app.scan --due
  ```
- **macOS `launchd` (`~/Library/LaunchAgents/local.simple-game-tracker.scan.plist`):**
  Run `ProgramArguments`: `["/path/to/simple-game-tracker/.venv/bin/python", "-m", "app.scan", "--due"]` with `WorkingDirectory` set to the repo path and `StartCalendarInterval` (e.g. Hour `9`, Minute `0`).
- **Windows Task Scheduler:**
  Create a daily task running `.venv\Scripts\python.exe` with arguments `-m app.scan --due` and **Start in** set to the repo folder.
- **Docker:**
  ```sh
  docker compose exec -T simple-game-tracker python -m app.scan --due
  ```

---

## Import & Export Formats

- **JSON batch / weekly scan contract:**
  Accepts either a bare `[...]` array or an object containing `"games": [...]` (plus optional `"source_batch"`, `"target_status"`, `"target_collection"`, `"tag_existing_with_collection"`).
- **CSV import:**
  Recognizes common spreadsheet header aliases (`Game Title`, `Platform`, `Release Date`, `Genre / Tags`, `Source Batch`, `Notes`, `Link`, `Collection`, `Date Played`, `Edition`).
- **Full v4 backup export / restore (`GET /api/export` → `POST /api/import`):**
  Exports `collections`, `games`, `ignored_games`, and saved `scans` (without `scan_runs` history). Importing a backup JSON preserves per-row statuses, collection settings, skipped titles, and saved scans.

---

## Development & Verification

```sh
# Install dev dependencies with uv
uv sync

# Syntax & test checks
node --check static/app.js
bash -n start "Start Simple Game Tracker.command"
uv run --offline --with httpx --with pytest python -m pytest -v
```

Tests are fully isolated in temporary directories with zero live network requests.

## License

[MIT](LICENSE)
