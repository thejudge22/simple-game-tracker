# Game Cover Thumbnails & Grid View — Implementation Plan

**Spec:** [2026-12-27-game-cover-thumbnails-design.md](../specs/2026-12-27-game-cover-thumbnails-design.md)

## Tasks
- [x] Save spec & plan docs; add `data/covers/` to `.gitignore`.
- [x] Implement `app/covers.py` (local cache, magic-byte validation, IGDB OAuth/search/ranking, Wikipedia & Open Graph fallbacks, unified search/fetch, background backfill manager).
- [x] Update `app/db.py` (`missing_covers` stat), `app/models.py` (`CoverFetchRequest`, `BackfillRequest`), and `app/main.py` (cover endpoints, cleanup hooks, background auto-fetch on create/import).
- [x] Update `start` to support optional local environment loading for `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET`, failing open if unavailable.
- [x] Update `static/index.html`, `static/styles.css`, and `static/app.js` with Table thumbnails, Game Tracker-style Cover Grid view, Table|Grid toggle, Edit/Add modal Cover Art editor & picker, and Fetch Covers backfill banner.
- [x] Update `tests/test_api.py` with isolated cover/fallback/backfill/cleanup tests and run full verification checklist (`node --check`, `bash -n`, `pytest`) + read-only IGDB smoke test.
