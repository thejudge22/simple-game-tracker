# Currently Playing Status Implementation Plan

**Goal:** Add `"playing"` (**Currently Playing**) as a first-class `games.status` value with its own **Library** sidebar view, quick transition buttons, status pills/badges, filter/modal/import/export/stats support, and an idempotent SQLite v2 → v3 migration.

**Spec:** `docs/superpowers/specs/2026-12-28-currently-playing-status-design.md`

## File Map

- `app/db.py` — Bump `SCHEMA_VERSION = 3`, add `'playing'` to `VALID_STATUSES` and `SCHEMA_SQL`, replace v2 table rebuild with regex-guarded `_migrate_games_table_v3`, add `playing` count in `compute_stats`.
- `app/models.py` — Add `"playing"` to `GameStatus`.
- `app/main.py` — Clear `date_skipped` when creating/updating status to `'playing'`; include `counts["playing"]` in `/api/export`.
- `static/index.html` — Add **Currently Playing** nav item under Library and `<option value="playing">` in filter, game, and import dialogs.
- `static/styles.css` — Add light/dark `--purple` / `--purple-soft` tokens, `.btn-playing`, `.stat-card.stat-purple`, `.pill-status-playing`, `.cover-card-playing-badge`.
- `static/app.js` — Wire `playing` view, sort default, sidebar count, header pills, columns, cover card badge, empty state, row actions, collection badges, modal smart defaults, and status labels.
- `AGENTS.md` — Update schema version, status sync invariants, and sidebar Library section.
- `tests/test_api.py` — Update v1 migration test to v3, add v2 → v3 migration idempotency test, and add full `playing` lifecycle/stats/import/export/HTML test.

## Verification

1. `node --check static/app.js`
2. `bash -n start "Start Game Tracker.command"`
3. `uv run --offline --with httpx --with pytest python -m pytest -v`
4. Run `init_db()` on `data/nintendo_games.db` and assert `PRAGMA user_version == 3`, `PRAGMA foreign_key_check == []`, and unchanged total/status counts.
