# Nintendo Game Tracker

A fast, local macOS web app for tracking Nintendo games (and future multi-platform libraries) using **FastAPI**, **SQLite** (single file), and **vanilla HTML/CSS/JS** with zero Node/npm build step.

---

## Quick Start

### Option 1: Finder (Double-Click)
Double-click **`Start Game Tracker.command`** in this folder. It launches the local server and opens the app in your default browser.

### Option 2: Terminal
```sh
./start
```

Options:
- `./start --no-open` — start the server without opening a browser tab
- `PORT=9000 ./start` — run on a different port (default: `8765`)

Once running:
- **App:** `http://127.0.0.1:8765`
- **API docs (Swagger UI):** `http://127.0.0.1:8765/docs`
- Press `Ctrl+C` in Terminal to stop the server.

> First-time setup (if `.venv` isn't present): run `uv sync` once from this folder. `start` resolves `uv` automatically (including `~/.local/bin/uv` when launched from Finder).

---

## Library & Workflow

The sidebar is split into three zones:

### Library *(active daily lists)*
- **Inbox** — Triage queue for newly imported or added games. Use 1-click **`To Play`**, **`Played`**, or **`Skip`** buttons to sort each game out of the queue.
- **To Play** — Your active backlog of unplayed games. Checking **`Played?`** automatically sets `date_played` to today and moves the game into **Archive → Played**.

### Collections *(curated & themed lists)*
- Starts with **Mario Games**, and supports unlimited custom collections (e.g., *2026 Played*, *Zelda Series*) via **`+`** next to Collections.
- Collections pull in **every linked game regardless of status** (`To Play`, `Played`, `Skipped`, `Inbox`, or unassigned/collection-only), displaying status pills, `Played?` checkboxes, inline `Date Played` pickers, and `Total / Played / Remaining` counters.
- Clicking **`+ To Play`** on a collection game adds it to your backlog without duplicating the row.
- Removing a game from a collection—or deleting a collection—never deletes the game from your library.

### Archive *(out of the way during daily use)*
- **Played** — Completed games with inline `Date Played`, collection pills, notes, and 1-click **`→ Inbox`** / **`→ To Play`** buttons.
- **Skipped** — Hidden archive of skipped games with `Date Skipped` and 1-click **`→ Inbox`** / **`→ To Play`** buttons.
- **All Games** — Full lookup table across **every** game and status in the database (including `Played`, `Skipped`, and unassigned collection-only entries), with Status and Played filters.

### Unchecking `Played?` Behavior
- **From Archive → Played:** Use the explicit **`→ To Play`** or **`→ Inbox`** buttons (which also clear `played` and `date_played`).
- **Unchecking `Played?` in a Collection or All Games:**
  - If the game belongs to **at least one collection**, `status` becomes unassigned (`NULL`) and `date_played` is cleared—so it stays right inside its collection (and **All Games**) as unplayed.
  - If the game belongs to **no collections**, it moves back to **`To Play`** so it never gets orphaned.

---

## Importing & Exporting

### Import JSON / CSV
Click **`Import JSON / CSV`** in the top bar to:
- Upload a **`.json`** or **`.csv`** file, **or** paste raw JSON directly.
- Choose a **Target Status** (`inbox` default, `to_play`, `played`, or `unassigned`), optional **Target Collection**, and optional **Default Source Batch**.
- Optionally check **"Also tag matching existing games with target collection"** to link already-tracked games without modifying their status or notes.

**Deduplication:** Imports match case-insensitively on `(normalized_title, edition_key)` against **all existing games**—including **`Played`** and **`Skipped`**—so weekly scans never re-add or overwrite games you have already triaged or beaten.

**JSON contract (`POST /api/import`):** Accepts either `{"source_batch": "...", "target_status": "inbox", "target_collection": null, "games": [...]}` or a bare JSON array `[...]`. Required field per game: `title`. Optional fields: `platform`, `release_date` (`YYYY-MM-DD`, `YYYY`, or `TBD`), `genre_tags`, `source_batch`, `notes`, `link`, `edition_key`, `cover_url`, `collections`.

**CSV contract (`POST /api/import/csv`):** Accepts standard headers (`title,platform,release_date,genre_tags,source_batch,notes,link,edition_key,collections`) as well as spreadsheet-style aliases (`Game Title`, `Release Date`, `Genre / Tags`, `Source Batch`, `URL`, etc.).

### Export JSON
Click **`Export JSON`** (`GET /api/export`) to download a dated JSON snapshot of the entire SQLite database.

### Database Storage & Resetting
Your live library lives in **`data/nintendo_games.db`** (SQLite, WAL mode, gitignored). Schema migrations run automatically on startup.
- To reset back to the original snapshot from `seed_data.json`, stop the server, delete `data/nintendo_games.db` (and any `-wal`/`-shm` files), and restart—it will re-initialize and seed automatically.

---

## Keyboard Shortcuts & UI Features

- **`/`** — Focus the search box from anywhere.
- **`Esc`** — Clear search (or blur the search box), cancel inline edits, or close dialogs.
- **Inline editing** — Click any **`Notes`** or **`Release Date`** cell to edit in place (`Enter` or blur saves, `Esc` cancels).
- **Sortable columns** — Click any column header to toggle ascending/descending sort (`Release Date` puts `TBD`/blank last).
- **Light / Dark theme** — Follows macOS system appearance automatically, with a header toggle to override and revert.

---

## Development & Verification

```sh
# Sync dependencies into .venv
uv sync

# Run the automated test suite (uses isolated temp SQLite DBs)
uv run --offline --with httpx --with pytest python -m pytest -v

# Check frontend JavaScript syntax
node --check static/app.js

# Verify launcher scripts syntax
bash -n start "Start Game Tracker.command"

# Run the idempotent seeder manually
uv run --offline python -m app.seed
```

> Original handoff specification and raw spreadsheet export remain in `HANDOFF.md` and `seed_data.json`.

---

## Phase 2 Roadmap (Future-Ready)

The SQLite schema (`app/db.py`) already includes nullable columns (`play_status`, `cover_url`, `external_source`, `external_id`, `collections.display_mode`, `collections.sort_order`, `game_collections.position`) and versioned migrations (`PRAGMA user_version = 2`) to support evolving toward a full Game Tracker app:

- **Card Grid view** (cover art on left, title/company subtitle, colored collection & progress pills) with per-collection `table` / `grid` toggle.
- **Ad-hoc Search & Add** backed by IGDB (or RAWG) to auto-populate cover art, company/publisher, release dates, and genres.
- **Expanded progress statuses** (`Not played`, `To play`, `Playing`, `Played`, `Not finished`).
- **Multi-platform support** (`PC`, `Mac`, etc. in addition to Nintendo platforms).
- **Statistics view** and collection color/icon customization.
